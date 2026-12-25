import asyncio
import json
from collections import Counter
from typing import Any

from .config import get_runtime_config
from .file_extract import format_attachment_block
from .history import (
    apply_trim,
    format_compacted_memory_system_text,
    image_tokens,
    is_image,
    message_text,
    replay_assistant,
    trimmed_keys,
)
from .llm_client import chat_completion_once, get_llama_status, tokenize_texts

FIDELITY_LEVELS: tuple[str, ...] = ("preserve_intent", "standard", "vague", "discard")
KEPT_LEVEL_ORDER: tuple[str, ...] = ("preserve_intent", "standard", "vague")
TIER_HEADINGS: dict[str, str] = {
    "preserve_intent": "### Preserved Intent",
    "standard": "### Standard Summary",
    "vague": "### Brief Context",
}

_LEVEL_ALIASES: dict[str, str] = {
    "preserve_intent": "preserve_intent",
    "preserve-intent": "preserve_intent",
    "preserve": "preserve_intent",
    "high": "preserve_intent",
    "high_fidelity": "preserve_intent",
    "keep": "preserve_intent",
    "standard": "standard",
    "medium": "standard",
    "normal": "standard",
    "summary": "standard",
    "vague": "vague",
    "brief": "vague",
    "low": "vague",
    "gist": "vague",
    "discard": "discard",
    "drop": "discard",
    "remove": "discard",
    "ignore": "discard",
}


def normalize_fidelity_level(level: str | None, default: str = "standard") -> str:
    if not level:
        return default
    cleaned = str(level).strip().lower().replace(" ", "_")
    if cleaned in _LEVEL_ALIASES:
        return _LEVEL_ALIASES[cleaned]
    if cleaned in FIDELITY_LEVELS:
        return cleaned
    return default


def _make_preview(text: str, limit: int = 180) -> str:
    collapsed = " ".join((text or "").split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: max(1, limit - 1)].rstrip() + "…"


def assemble_summary_markdown(sections: list[dict[str, Any]]) -> str:
    grouped: dict[str, list[dict[str, str]]] = {lvl: [] for lvl in KEPT_LEVEL_ORDER}
    for sec in sections or []:
        level = normalize_fidelity_level(sec.get("level"), "standard")
        if level == "discard" or level not in grouped:
            continue
        title = str(sec.get("title") or "Topic").strip() or "Topic"
        content = str(sec.get("content") or "").strip()
        if not content:
            continue
        grouped[level].append({"title": title, "content": content})

    blocks: list[str] = []
    for level in KEPT_LEVEL_ORDER:
        items = grouped[level]
        if not items:
            continue
        blocks.append(TIER_HEADINGS[level])
        for item in items:
            blocks.append(f"#### {item['title']}\n{item['content']}")
    return "\n\n".join(blocks).strip()


def _sent_text(m: dict[str, Any], trimmed: set[str]) -> str:
    if m.get("role") != "assistant":
        return m.get("content") or ""
    return "\n".join(message_text(x) for x in apply_trim(replay_assistant(m), trimmed))


def _attachment_text(att: dict[str, Any]) -> str:
    return "" if is_image(att) else format_attachment_block(att.get("name", "file"), att.get("content", ""))


async def compute_context_usage(
    conv: dict[str, Any],
    *,
    system_prompt: str | None = None,
    tool_schemas: list[dict[str, Any]] | None = None,
    draft_text: str = "",
    draft_attachments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    cfg = get_runtime_config()
    resolved_sys = (
        conv.get("system_prompt", "") if system_prompt is None else system_prompt
    ) or ""
    sys_text = resolved_sys.strip()
    tools_text = json.dumps(tool_schemas, ensure_ascii=False) if tool_schemas else ""

    active_compaction = conv.get("active_compaction")
    covered_ids: set[str] = set()
    memory_summary = ""
    memory_system_text = ""
    if active_compaction:
        covered_ids = set(active_compaction.get("covered_message_ids") or [])
        memory_summary = (active_compaction.get("summary_markdown") or "").strip()
        memory_system_text = format_compacted_memory_system_text(memory_summary)

    active_messages = [
        m
        for m in (conv.get("messages") or [])
        if m.get("role") in ("user", "assistant") and m.get("id") not in covered_ids
    ]

    draft_att_list = draft_attachments or []

    texts: list[str] = [
        sys_text,
        tools_text,
        memory_system_text,
        draft_text or "",
    ]
    image_counts: dict[int, int] = {}
    trimmed = trimmed_keys(str(conv.get("id") or ""))
    msg_text_indices: list[int] = []
    msg_att_indices: list[list[tuple[int, dict[str, Any]]]] = []
    for m in active_messages:
        msg_text_indices.append(len(texts))
        texts.append(_sent_text(m, trimmed))
        att_refs: list[tuple[int, dict[str, Any]]] = []
        if m.get("role") == "user":
            for a in m.get("attachments") or []:
                att_refs.append((len(texts), a))
                if is_image(a):
                    image_counts[len(texts)] = image_tokens(a)
                texts.append(_attachment_text(a))
        msg_att_indices.append(att_refs)

    draft_att_indices: list[int] = []
    for a in draft_att_list:
        draft_att_indices.append(len(texts))
        if is_image(a):
            image_counts[len(texts)] = image_tokens(a)
        texts.append(_attachment_text(a))

    llama_status, (tok_counts, exact) = await asyncio.gather(
        get_llama_status(),
        tokenize_texts(texts),
    )
    tok_counts = [image_counts.get(i, n) for i, n in enumerate(tok_counts)]

    live_n_ctx = llama_status.get("n_ctx") if isinstance(llama_status, dict) else None
    if llama_status and llama_status.get("state") == "ready" and isinstance(live_n_ctx, int) and live_n_ctx > 0:
        n_ctx = live_n_ctx
    else:
        n_ctx = int(cfg.get("ctx_size") or 32768)

    sys_tokens = tok_counts[0]
    tools_tokens = tok_counts[1]
    memory_tokens = tok_counts[2]
    draft_tokens = tok_counts[3]

    active_turns: list[dict[str, Any]] = []
    if memory_system_text:
        active_turns.append(
            {
                "turn_index": 0,
                "message_id": None,
                "role": "memory",
                "preview": _make_preview(memory_summary),
                "content": memory_summary,
                "tokens": memory_tokens,
                "attachments": [],
                "created_at": active_compaction.get("created_at", "") if active_compaction else "",
            }
        )

    messages_tokens = 0
    history_att_tokens = 0
    for idx, m in enumerate(active_messages, start=1):
        m_tok = tok_counts[msg_text_indices[idx - 1]]
        messages_tokens += m_tok
        att_items: list[dict[str, Any]] = []
        att_tok_sum = 0
        for t_idx, att in msg_att_indices[idx - 1]:
            a_tok = tok_counts[t_idx]
            att_tok_sum += a_tok
            history_att_tokens += a_tok
            att_items.append(
                {
                    "name": att.get("name", "attachment"),
                    "tokens": a_tok,
                    "preview": _make_preview(att.get("content", ""), 160),
                }
            )
        active_turns.append(
            {
                "turn_index": idx,
                "message_id": m.get("id"),
                "role": m.get("role"),
                "preview": _make_preview(m.get("content", "")),
                "content": m.get("content", "") or "",
                "tokens": m_tok + att_tok_sum,
                "attachments": att_items,
                "created_at": m.get("created_at", ""),
            }
        )

    draft_att_tokens = sum(tok_counts[i] for i in draft_att_indices)
    attachments_tokens = history_att_tokens + draft_att_tokens

    breakdown = {
        "system_prompt": sys_tokens,
        "tool_schemas": tools_tokens,
        "compacted_memory": memory_tokens,
        "messages": messages_tokens,
        "attachments": attachments_tokens,
        "draft": draft_tokens,
    }
    used_tokens = sum(breakdown.values())
    percent = round((used_tokens / n_ctx) * 100, 1) if n_ctx > 0 else 0.0

    return {
        "n_ctx": n_ctx,
        "used_tokens": used_tokens,
        "remaining_tokens": max(0, n_ctx - used_tokens),
        "percent": percent,
        "exact": bool(exact),
        "breakdown": breakdown,
        "active_turns": active_turns,
        "active_message_count": len(active_messages),
        "total_message_count": len(conv.get("messages") or []),
        "has_active_compaction": bool(memory_summary),
    }


def _trim_text_middle(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    if max_chars <= 48:
        return text[:max_chars]
    marker = "\n...[trimmed for context budget]...\n"
    avail = max(12, max_chars - len(marker))
    head = int(avail * 0.65)
    tail = avail - head
    return text[:head].rstrip() + marker + (text[-tail:].lstrip() if tail > 0 else "")


COMPACT_WAIT_SECONDS = 3600.0
CHARS_PER_TOKEN = 3.2
DETAIL_SHARE = 0.4
TOPIC_DETAIL_CHARS = 1500

Piece = tuple[bool, str, str]


def _assistant_pieces(m: dict[str, Any]) -> list[Piece]:
    pieces: list[Piece] = []
    for msg in replay_assistant(m):
        text = str(msg.get("content") or "").strip()
        if msg["role"] == "tool":
            pieces.append((True, "[Tool result]\n", text or "(empty)"))
            continue
        if text:
            pieces.append((False, "", text))
        for call in msg.get("tool_calls") or []:
            pieces.append((True, f"[Tool call: {call['function']['name']}] ", call["function"]["arguments"]))
    return pieces


def _turn_pieces(turn: dict[str, Any], messages: dict[str, dict[str, Any]]) -> list[Piece]:
    role = turn.get("role", "user")
    label = {"memory": "PRIOR COMPACTED MEMORY", "assistant": "ASSISTANT"}.get(role, "USER")
    message = messages.get(str(turn.get("message_id") or "")) or {}
    pieces: list[Piece] = [(False, f"[Turn {turn['turn_index']} | {label} | {turn.get('tokens', 0)} tok]", "")]
    raw_atts = message.get("attachments") or []
    for idx, att in enumerate(turn.get("attachments") or []):
        raw = raw_atts[idx].get("content") if idx < len(raw_atts) else ""
        body = raw or att.get("content") or att.get("preview", "") or "(image)"
        pieces.append((True, f"[Attachment: {att.get('name', 'file')} ({att.get('tokens', 0)} tok)]\n", body))
    said = _assistant_pieces(message) if role == "assistant" and message else []
    content = (turn.get("content") or "").strip()
    if not said and content:
        said = [(False, "", content)]
    pieces.extend(said)
    return pieces if len(pieces) > 1 else [*pieces, (False, "", "(empty)")]


def _even_cap(sizes: list[int], budget: int) -> int:
    if sum(sizes) <= budget:
        return max(sizes, default=0)
    left = budget
    ordered = sorted(sizes)
    for idx, size in enumerate(ordered):
        share = left // (len(ordered) - idx)
        if size > share:
            return share
        left -= size
    return ordered[-1]


def _format_transcript(
    turns: list[dict[str, Any]],
    char_budget: int,
    conv: dict[str, Any] | None = None,
    detail_chars: int | None = None,
) -> str:
    messages = {str(m["id"]): m for m in (conv or {}).get("messages") or [] if m.get("id")}
    blocks = [_turn_pieces(t, messages) for t in turns]
    pieces = [p for block in blocks for p in block]
    budget = max(400, char_budget) - sum(len(head) + 2 for _, head, _ in pieces) - 5 * len(blocks)
    budget = max(budget, 40 * len(pieces))
    limit = detail_chars if detail_chars is not None else budget
    detail = [min(len(text), limit) for is_detail, _, text in pieces if is_detail]
    talk = [len(text) for is_detail, _, text in pieces if not is_detail]
    detail_budget = min(sum(detail), max(budget - sum(talk), int(budget * DETAIL_SHARE)))
    caps = {True: _even_cap(detail, detail_budget), False: _even_cap(talk, budget - detail_budget)}
    return "\n\n---\n\n".join(
        "\n\n".join(head + _trim_text_middle(text, caps[is_detail]) for is_detail, head, text in block) for block in blocks
    )


async def _fit_transcript(
    turns: list[dict[str, Any]],
    token_budget: int,
    conv: dict[str, Any] | None = None,
    detail_chars: int | None = None,
) -> str:
    char_budget = int(token_budget * CHARS_PER_TOKEN)
    transcript = _format_transcript(turns, char_budget, conv, detail_chars)
    counts, _ = await tokenize_texts([transcript])
    if counts[0] > token_budget:
        char_budget = int(min(char_budget, len(transcript)) * token_budget / counts[0] * 0.95)
        transcript = _format_transcript(turns, char_budget, conv, detail_chars)
    return transcript


def _extract_json_object(raw_text: str, key: str) -> dict[str, Any] | None:
    text = raw_text or ""
    decoder = json.JSONDecoder(strict=False)
    start = text.find("{")
    while start != -1:
        try:
            obj, _ = decoder.raw_decode(text, start)
        except ValueError:
            obj = None
        if isinstance(obj, dict) and isinstance(obj.get(key), list):
            return obj
        start = text.find("{", start + 1)
    return None


def _coerce_turn_indices(raw_indices: Any, valid_set: set[int]) -> list[int]:
    if not isinstance(raw_indices, list):
        return []
    found: set[int] = set()
    for item in raw_indices:
        try:
            found.add(int(item))
        except (TypeError, ValueError):
            continue
    return sorted(found & valid_set)


def _text_of(item: dict[str, Any], key: str) -> str:
    return str(item.get(key) or "").strip()


async def _ask_model(system: str, user: str, max_tokens: int, cut_off_error: str = "") -> str:
    return await chat_completion_once(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        temperature=0.2,
        max_tokens=max_tokens,
        enable_thinking=False,
        wait_seconds=COMPACT_WAIT_SECONDS,
        cut_off_error=cut_off_error,
    )


_TOPICS_SYSTEM = (
    "You are an expert conversation analyst preparing non-destructive context compaction.\n"
    "Cluster the numbered conversation turns into coherent topic threads.\n"
    "Turns on the same topic MAY be non-contiguous (e.g. [1, 2, 5, 7]), and a turn MAY appear "
    "in multiple threads if it addresses multiple topics.\n"
    "Assign each thread one recommended_level from:\n"
    '- "preserve_intent": Core goals, decisions, constraints, code/file/API specs, bug fixes, user preferences.\n'
    '- "standard": Useful discussion/outcomes needing a balanced summary.\n'
    '- "vague": Minor background/tangents needing only a 1-2 sentence gist.\n'
    '- "discard": Obsolete false starts, small talk, resolved dead ends, or redundant output.\n'
    "Return ONLY valid JSON with keys `threads` and `questions` (max 2 brief clarifying questions "
    "only if genuinely ambiguous; otherwise empty array `[]`)."
)

_TOPICS_FORMAT = """Respond with JSON matching this exact schema:
{
  "threads": [
    {
      "id": "t1",
      "title": "Short Topic Title",
      "gist": "1-sentence summary of this thread.",
      "turn_indices": [1, 2],
      "recommended_level": "preserve_intent",
      "reason": "1-line explanation of recommended fidelity.",
      "superseded_note": ""
    }
  ],
  "questions": [
    {"id": "q1", "question": "Optional clarifying question only if genuinely needed."}
  ]
}"""


async def _topics_prompt(
    turns: list[dict[str, Any]], n_ctx: int, custom_instructions: str, conv: dict[str, Any] | None
) -> str:
    prompt_tokens = max(256, int(n_ctx * 0.72))
    overhead = 520 if prompt_tokens > 900 else int(prompt_tokens * 0.3)
    transcript = await _fit_transcript(turns, max(200, prompt_tokens - overhead), conv, TOPIC_DETAIL_CHARS)
    focus = custom_instructions.strip()
    return (
        f"Active turn indices to cover: {[int(t['turn_index']) for t in turns]}\n"
        + (f"\nUser focus instructions:\n{focus}\n" if focus else "")
        + f"\nTranscript:\n{transcript}\n\n{_TOPICS_FORMAT}"
    )


def _free_id(wanted: str, used: set[str]) -> str:
    free, number = wanted, 1
    while free in used:
        number += 1
        free = f"{wanted}_{number}"
    used.add(free)
    return free


def _read_topics(raw_threads: list[Any], turn_by_idx: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    topics: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    for idx, item in enumerate(raw_threads, start=1):
        if not isinstance(item, dict):
            continue
        indices = _coerce_turn_indices(item.get("turn_indices"), set(turn_by_idx))
        if not indices:
            continue
        level = normalize_fidelity_level(item.get("recommended_level"), "standard")
        topics.append(
            {
                "id": _free_id(_text_of(item, "id") or f"t{idx}", used_ids),
                "title": _text_of(item, "title") or f"Topic {len(topics) + 1}",
                "gist": _text_of(item, "gist") or _make_preview(turn_by_idx[indices[0]].get("content", ""), 120),
                "turn_indices": indices,
                "recommended_level": level,
                "reason": _text_of(item, "reason") or f"Recommended {level.replace('_', ' ')} based on thread content.",
                "superseded_note": _text_of(item, "superseded_note"),
            }
        )
    return topics


def _whole_chat_topic(indices: list[int]) -> dict[str, Any]:
    return {
        "id": "t1",
        "title": "Conversation History",
        "gist": "The whole chat as one topic.",
        "turn_indices": list(indices),
        "recommended_level": "standard",
        "reason": "",
        "superseded_note": "",
        "unread": True,
    }


def _leftover_topic(indices: list[int], used_ids: set[str]) -> dict[str, Any]:
    return {
        "id": _free_id("t_uncategorized", used_ids),
        "title": "Uncategorized / Other",
        "gist": "Conversation turns not assigned to another topic thread.",
        "turn_indices": indices,
        "recommended_level": "standard",
        "reason": "Added automatically so every turn is accounted for before compaction.",
        "superseded_note": "",
    }


def _read_questions(raw_questions: Any) -> list[dict[str, str]]:
    questions: list[dict[str, str]] = []
    for idx, item in enumerate(raw_questions if isinstance(raw_questions, list) else [], start=1):
        entry = item if isinstance(item, dict) else {"question": item if isinstance(item, str) else ""}
        text = _text_of(entry, "question")
        if text:
            questions.append({"id": _text_of(entry, "id") or f"q{idx}", "question": text})
    return questions[:2]


async def analyze_conversation_threads(
    context_usage: dict[str, Any],
    *,
    custom_instructions: str = "",
    conv: dict[str, Any] | None = None,
) -> dict[str, Any]:
    turns = context_usage.get("active_turns") or []
    if not turns:
        return {"threads": [], "questions": [], "total_turns": 0, "all_turn_indices": [], "parse_fallback": False}

    n_ctx = int(context_usage.get("n_ctx") or 32768)
    prompt = await _topics_prompt(turns, n_ctx, custom_instructions or "", conv)
    raw = await _ask_model(_TOPICS_SYSTEM, prompt, min(4096, max(512, int(n_ctx * 0.2))))
    parsed = _extract_json_object(raw, "threads") or {}

    turn_by_idx = {int(t["turn_index"]): t for t in turns}
    all_indices = list(turn_by_idx)
    topics = _read_topics(parsed.get("threads") or [], turn_by_idx)
    unreadable = not topics
    if unreadable:
        topics = [_whole_chat_topic(all_indices)]

    uses = Counter(idx for topic in topics for idx in topic["turn_indices"])
    left_over = [idx for idx in all_indices if idx not in uses]
    if left_over:
        topics.append(_leftover_topic(left_over, {topic["id"] for topic in topics}))
    for topic in topics:
        topic["source_tokens"] = sum(int(turn_by_idx[idx].get("tokens") or 0) for idx in topic["turn_indices"])
        topic["shared_turn_indices"] = [idx for idx in topic["turn_indices"] if uses[idx] > 1]
        topic["total_turns"] = len(turns)
        topic["all_turn_indices"] = list(all_indices)

    return {
        "threads": topics,
        "questions": _read_questions(parsed.get("questions")),
        "total_turns": len(turns),
        "all_turn_indices": all_indices,
        "parse_fallback": unreadable,
    }


_SUMMARY_SYSTEM = (
    "You are synthesizing a non-destructive compacted conversation memory for an AI coding/chat harness.\n"
    "Follow the exact fidelity level requested for each kept topic thread:\n"
    '- "preserve_intent": High fidelity. Preserve exact goals, architectural decisions, constraints, '
    "file paths, symbol/API names, commands, edge cases, and user preferences; strip only conversational filler.\n"
    '- "standard": Balanced summary of key points, decisions, and concrete outcomes.\n'
    '- "vague": Brief 1-2 sentence high-level gist only.\n'
    "Turns include attachments, tool calls and tool results. Keep the facts, paths, numbers and errors from them "
    "that the kept topics still depend on, because the originals will no longer be sent.\n"
    "CRITICAL: Any topic listed under Discarded Topics MUST BE COMPLETELY EXCLUDED, even if mentioned inside a shared turn.\n"
    'Return ONLY valid JSON: {"sections": [{"id": "...", "title": "...", "level": "...", "content": "..."}]}.'
)
_SUMMARY_FORMAT = (
    "Respond with JSON ONLY matching:\n"
    '{"sections": [{"id": "t1", "title": "Topic Title", "level": "preserve_intent", "content": "..."}]}'
)
_SUMMARY_CUT_OFF = "It got too long and was cut off. Choose a lower level for some topics, or try again."
_SUMMARY_UNREADABLE = "The model's answer couldn't be read. Try again."


def _chosen_topics(threads: list[dict[str, Any]], turn_by_idx: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    chosen = []
    for idx, th in enumerate(threads or [], start=1):
        indices = _coerce_turn_indices(th.get("turn_indices"), set(turn_by_idx))
        tokens = th.get("source_tokens")
        if tokens is None:
            tokens = sum(int(turn_by_idx[i].get("tokens") or 0) for i in indices)
        chosen.append(
            {
                "id": _text_of(th, "id") or f"t{idx}",
                "title": _text_of(th, "title") or f"Topic {idx}",
                "gist": _text_of(th, "gist"),
                "level": normalize_fidelity_level(th.get("level") or th.get("recommended_level"), "standard"),
                "turn_indices": indices,
                "source_tokens": int(tokens or 0),
            }
        )
    return chosen


async def _summary_transcript(
    kept: list[dict[str, Any]], turn_by_idx: dict[int, dict[str, Any]], n_ctx: int, conv: dict[str, Any] | None
) -> str:
    indices = sorted({i for topic in kept for i in topic["turn_indices"]}) or list(turn_by_idx)
    prompt_tokens = max(256, int(n_ctx * 0.65))
    overhead = 700 if prompt_tokens > 1100 else int(prompt_tokens * 0.35)
    return await _fit_transcript([turn_by_idx[i] for i in indices], max(200, prompt_tokens - overhead), conv)


def _summary_prompt(
    kept: list[dict[str, Any]],
    discarded: list[dict[str, Any]],
    transcript: str,
    answers: dict[str, str] | None,
    questions: list[dict[str, Any]] | None,
    custom_instructions: str,
) -> str:
    asked = {str(q["id"]): str(q["question"]).strip() for q in questions or [] if q.get("id") and q.get("question")}
    given = {str(key): str(value or "").strip() for key, value in (answers or {}).items()}
    plan = [f"- id={t['id']} | title={json.dumps(t['title'])} | level={t['level']} | turns={t['turn_indices']}" for t in kept]
    dropped = [f"- {t['title']}: {t['gist']}" if t["gist"] else f"- {t['title']}" for t in discarded]
    replies = [f"- Q ({asked.get(key, key)}): {value}" for key, value in given.items() if value]
    sections = [
        ("Kept Topic Threads & Requested Fidelity Levels:", "\n".join(plan)),
        ("Discarded Topics (MUST EXCLUDE even if partially present in shared turns):", "\n".join(dropped)),
        ("User Answers to Clarifying Questions:", "\n".join(replies)),
        ("Extra User Instructions:", (custom_instructions or "").strip()),
        ("Relevant Conversation Transcript:", transcript),
    ]
    return "\n\n".join([*(f"{head}\n{body}" for head, body in sections if body), _SUMMARY_FORMAT])


def _read_sections(raw: str, kept: list[dict[str, Any]]) -> list[dict[str, Any]]:
    parsed = _extract_json_object(raw, "sections")
    if parsed is None:
        if not raw.strip() or raw.lstrip().startswith("{") or '"sections"' in raw:
            raise RuntimeError(_SUMMARY_UNREADABLE)
        title = kept[0]["title"] if len(kept) == 1 else "Compacted Memory"
        return [{"id": kept[0]["id"], "title": title, "level": kept[0]["level"], "content": raw.strip()}]

    by_id = {topic["id"]: topic for topic in kept}
    by_title = {topic["title"].lower(): topic for topic in kept}
    sections: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    for idx, item in enumerate(parsed["sections"], start=1):
        content = _text_of(item, "content") if isinstance(item, dict) else ""
        if not content:
            continue
        title = _text_of(item, "title")
        topic = by_id.get(_text_of(item, "id")) or by_title.get(title.lower()) or {}
        level = topic.get("level") or normalize_fidelity_level(item.get("level"), "standard")
        if level == "discard":
            continue
        sections.append(
            {
                "id": _free_id(topic.get("id") or _text_of(item, "id") or f"s{idx}", used_ids),
                "title": title or topic.get("title") or f"Compacted Section {idx}",
                "level": level,
                "content": content,
            }
        )
    return _with_left_out_topics(sections, kept, used_ids)


def _with_left_out_topics(
    sections: list[dict[str, Any]], kept: list[dict[str, Any]], written: set[str]
) -> list[dict[str, Any]]:
    left_out = [
        {
            "id": topic["id"],
            "title": topic["title"],
            "level": topic["level"],
            "content": topic["gist"] or topic["title"],
            "left_out": True,
        }
        for topic in kept
        if topic["id"] not in written
    ]
    return [*sections, *left_out]


async def generate_compaction_preview(
    context_usage: dict[str, Any],
    threads: list[dict[str, Any]],
    *,
    answers: dict[str, str] | None = None,
    questions: list[dict[str, Any]] | None = None,
    custom_instructions: str = "",
    conv: dict[str, Any] | None = None,
) -> dict[str, Any]:
    turns = context_usage.get("active_turns") or []
    turn_by_idx = {int(t["turn_index"]): t for t in turns}
    n_ctx = int(context_usage.get("n_ctx") or 32768)
    topics = _chosen_topics(threads, turn_by_idx)
    kept = [topic for topic in topics if topic["level"] != "discard"]
    discarded = [{k: v for k, v in topic.items() if k != "level"} for topic in topics if topic["level"] == "discard"]

    sections: list[dict[str, Any]] = []
    summary, tokens_after, exact = "", 0, bool(context_usage.get("exact"))
    if kept:
        transcript = await _summary_transcript(kept, turn_by_idx, n_ctx, conv)
        prompt = _summary_prompt(kept, discarded, transcript, answers, questions, custom_instructions)
        raw = await _ask_model(_SUMMARY_SYSTEM, prompt, min(8192, max(1024, int(n_ctx * 0.25))), _SUMMARY_CUT_OFF)
        sections = _read_sections(raw, kept)
        summary = assemble_summary_markdown(sections)
        memory = format_compacted_memory_system_text(summary)
        (*section_tokens, tokens_after), exact = await tokenize_texts([*(s["content"] for s in sections), memory])
        for section, tokens in zip(sections, section_tokens):
            section["tokens"] = tokens

    tokens_before = sum(int(t.get("tokens") or 0) for t in turns)
    saved = tokens_before - tokens_after
    return {
        "sections": sections,
        "discarded": discarded,
        "summary_markdown": summary,
        "tokens_before": tokens_before,
        "tokens_after": tokens_after,
        "saved_tokens": saved,
        "saved_percent": round(saved / tokens_before * 100, 1) if tokens_before else 0.0,
        "covered_message_ids": [str(t["message_id"]) for t in turns if t.get("message_id")],
        "exact": bool(exact),
    }
