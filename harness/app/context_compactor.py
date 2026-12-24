import asyncio
import json
import re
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
    """Assemble edited/generated sections into clean Markdown grouped by fidelity tier."""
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
    """
    Compute live context window token usage & per-turn breakdown for a conversation.
    Uses llama-server /tokenize when online, with deterministic ~3.8 chars/tok fallback.
    """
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


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    """Robustly extract a JSON object from LLM output, handling code fences."""
    if not raw_text:
        return None
    text = raw_text.strip()

    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, flags=re.IGNORECASE)
    if fence_match:
        fenced_inner = fence_match.group(1).strip()
        try:
            obj = json.loads(fenced_inner)
            if isinstance(obj, dict):
                return obj
        except ValueError:
            text = fenced_inner

    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except ValueError:
        pass

    # Scan for balanced {...} JSON object candidates
    depth = 0
    start_idx = -1
    in_str = False
    escaped = False
    for idx, ch in enumerate(text):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_str:
            escaped = True
            continue
        if ch == '"':
            in_str = not in_str
            continue
        if in_str:
            continue
        if ch == "{":
            if depth == 0:
                start_idx = idx
            depth += 1
        elif ch == "}":
            if depth > 0:
                depth -= 1
                if depth == 0 and start_idx != -1:
                    candidate = text[start_idx : idx + 1]
                    try:
                        obj = json.loads(candidate)
                        if isinstance(obj, dict):
                            return obj
                    except ValueError:
                        start_idx = -1
    return None


def _coerce_turn_indices(raw_indices: Any, valid_set: set[int]) -> list[int]:
    if not isinstance(raw_indices, list):
        return []
    seen: set[int] = set()
    cleaned: list[int] = []
    for item in raw_indices:
        try:
            val = int(item)
        except (TypeError, ValueError):
            continue
        if val in valid_set and val not in seen:
            seen.add(val)
            cleaned.append(val)
    cleaned.sort()
    return cleaned


async def analyze_conversation_threads(
    context_usage: dict[str, Any],
    *,
    custom_instructions: str = "",
    conv: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Pass 1: Cluster active turns (including non-contiguous & shared turns) into topic threads,
    recommend fidelity levels, optionally ask up to 2 clarifying questions, and guarantee
    zero silent coverage loss across all active turns.
    """
    active_turns = context_usage.get("active_turns") or []
    n_ctx = int(context_usage.get("n_ctx") or 32768)
    all_turn_indices = [int(t["turn_index"]) for t in active_turns]
    total_turns = len(active_turns)

    if not active_turns:
        return {
            "threads": [],
            "questions": [],
            "total_turns": 0,
            "all_turn_indices": [],
            "parse_fallback": False,
        }

    # Bound transcript safely within int(n_ctx * 0.72)
    max_prompt_tokens = max(256, int(n_ctx * 0.72))
    prompt_overhead = 520 if max_prompt_tokens > 900 else int(max_prompt_tokens * 0.3)
    transcript_budget = max(200, max_prompt_tokens - prompt_overhead)
    transcript = await _fit_transcript(active_turns, transcript_budget, conv, TOPIC_DETAIL_CHARS)

    extra_note = (
        f"\nUser focus instructions:\n{custom_instructions.strip()}\n"
        if custom_instructions and custom_instructions.strip()
        else ""
    )

    system_msg = (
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

    user_msg = (
        f"Active turn indices to cover: {all_turn_indices}\n"
        f"{extra_note}\n"
        "Transcript:\n"
        f"{transcript}\n\n"
        "Respond with JSON matching this exact schema:\n"
        "{\n"
        '  "threads": [\n'
        "    {\n"
        '      "id": "t1",\n'
        '      "title": "Short Topic Title",\n'
        '      "gist": "1-sentence summary of this thread.",\n'
        '      "turn_indices": [1, 2],\n'
        '      "recommended_level": "preserve_intent",\n'
        '      "reason": "1-line explanation of recommended fidelity.",\n'
        '      "superseded_note": ""\n'
        "    }\n"
        "  ],\n"
        '  "questions": [\n'
        '    {"id": "q1", "question": "Optional clarifying question only if genuinely needed."}\n'
        "  ]\n"
        "}"
    )

    out_max_tokens = min(2048, max(512, int(n_ctx * 0.2)))
    raw = await chat_completion_once(
        [
            {"role": "system", "content": system_msg},
            {"role": "user", "content": user_msg},
        ],
        temperature=0.2,
        max_tokens=out_max_tokens,
        enable_thinking=False,
        wait_seconds=COMPACT_WAIT_SECONDS,
    )

    parsed = _extract_json_object(raw)
    valid_set = set(all_turn_indices)
    turn_by_idx = {int(t["turn_index"]): t for t in active_turns}
    parse_fallback = False

    normalized_threads: list[dict[str, Any]] = []
    used_thread_ids: set[str] = set()

    raw_threads = parsed.get("threads") if isinstance(parsed, dict) else None
    if isinstance(raw_threads, list):
        for idx, item in enumerate(raw_threads, start=1):
            if not isinstance(item, dict):
                continue
            indices = _coerce_turn_indices(item.get("turn_indices"), valid_set)
            if not indices:
                continue
            tid = str(item.get("id") or f"t{idx}").strip() or f"t{idx}"
            while tid in used_thread_ids:
                tid = f"{tid}_{idx}"
            used_thread_ids.add(tid)

            title = str(item.get("title") or f"Topic {len(normalized_threads) + 1}").strip()
            gist = str(item.get("gist") or "").strip()
            rec_level = normalize_fidelity_level(item.get("recommended_level"), "standard")
            reason = str(item.get("reason") or "").strip()
            superseded = str(item.get("superseded_note") or "").strip()

            normalized_threads.append(
                {
                    "id": tid,
                    "title": title or f"Topic {len(normalized_threads) + 1}",
                    "gist": gist or _make_preview(turn_by_idx[indices[0]].get("content", ""), 120),
                    "turn_indices": indices,
                    "recommended_level": rec_level,
                    "reason": reason or f"Recommended {rec_level.replace('_', ' ')} based on thread content.",
                    "superseded_note": superseded,
                }
            )

    if not normalized_threads:
        parse_fallback = True
        normalized_threads.append(
            {
                "id": "t1",
                "title": "Conversation History",
                "gist": "All active conversation turns grouped via fallback.",
                "turn_indices": list(all_turn_indices),
                "recommended_level": "standard",
                "reason": "Fallback grouping used because topic clustering JSON could not be parsed.",
                "superseded_note": "",
            }
        )
        used_thread_ids.add("t1")

    # Guarantee zero silent coverage loss across all active turns
    covered_indices = {idx for th in normalized_threads for idx in th["turn_indices"]}
    missing_indices = [idx for idx in all_turn_indices if idx not in covered_indices]
    if missing_indices:
        uncat_id = "t_uncategorized"
        suffix = 1
        while uncat_id in used_thread_ids:
            suffix += 1
            uncat_id = f"t_uncategorized_{suffix}"
        used_thread_ids.add(uncat_id)
        normalized_threads.append(
            {
                "id": uncat_id,
                "title": "Uncategorized / Other",
                "gist": "Conversation turns not assigned to another topic thread.",
                "turn_indices": missing_indices,
                "recommended_level": "standard",
                "reason": "Added automatically so every turn is accounted for before compaction.",
                "superseded_note": "",
            }
        )

    ref_counts: dict[int, int] = {idx: 0 for idx in all_turn_indices}
    for th in normalized_threads:
        for idx in th["turn_indices"]:
            ref_counts[idx] = ref_counts.get(idx, 0) + 1

    for th in normalized_threads:
        th["source_tokens"] = sum(int(turn_by_idx[idx].get("tokens") or 0) for idx in th["turn_indices"])
        th["shared_turn_indices"] = [idx for idx in th["turn_indices"] if ref_counts.get(idx, 0) > 1]
        th["total_turns"] = total_turns
        th["all_turn_indices"] = list(all_turn_indices)

    normalized_questions: list[dict[str, str]] = []
    raw_questions = parsed.get("questions") if isinstance(parsed, dict) else None
    if isinstance(raw_questions, list):
        for q_idx, q in enumerate(raw_questions, start=1):
            if len(normalized_questions) >= 2:
                break
            if isinstance(q, str):
                q_text = q.strip()
                q_id = f"q{q_idx}"
            elif isinstance(q, dict):
                q_text = str(q.get("question") or "").strip()
                q_id = str(q.get("id") or f"q{q_idx}").strip() or f"q{q_idx}"
            else:
                continue
            if q_text:
                normalized_questions.append({"id": q_id, "question": q_text})

    return {
        "threads": normalized_threads,
        "questions": normalized_questions,
        "total_turns": total_turns,
        "all_turn_indices": all_turn_indices,
        "parse_fallback": parse_fallback,
    }


async def generate_compaction_preview(
    context_usage: dict[str, Any],
    threads: list[dict[str, Any]],
    *,
    answers: dict[str, str] | None = None,
    questions: list[dict[str, Any]] | None = None,
    custom_instructions: str = "",
    conv: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Pass 2: Synthesize fidelity-guided compacted memory sections, excluding discarded-only turns
    and discarded topics, then tokenize sections & assembled markdown.
    """
    active_turns = context_usage.get("active_turns") or []
    n_ctx = int(context_usage.get("n_ctx") or 32768)
    turn_by_idx = {int(t["turn_index"]): t for t in active_turns}
    valid_set = set(turn_by_idx.keys())
    tokens_before = sum(int(t.get("tokens") or 0) for t in active_turns)
    covered_message_ids = [
        str(t["message_id"]) for t in active_turns if t.get("message_id")
    ]

    normalized_threads: list[dict[str, Any]] = []
    for idx, th in enumerate(threads or [], start=1):
        tid = str(th.get("id") or f"t{idx}").strip() or f"t{idx}"
        title = str(th.get("title") or f"Topic {idx}").strip() or f"Topic {idx}"
        gist = str(th.get("gist") or "").strip()
        level = normalize_fidelity_level(th.get("level") or th.get("recommended_level"), "standard")
        turn_indices = _coerce_turn_indices(th.get("turn_indices"), valid_set)
        src_tok = th.get("source_tokens")
        if src_tok is None:
            src_tok = sum(int(turn_by_idx[i].get("tokens") or 0) for i in turn_indices)
        normalized_threads.append(
            {
                "id": tid,
                "title": title,
                "gist": gist,
                "level": level,
                "turn_indices": turn_indices,
                "source_tokens": int(src_tok or 0),
            }
        )

    kept_threads = [th for th in normalized_threads if th["level"] != "discard"]
    discarded_threads = [th for th in normalized_threads if th["level"] == "discard"]

    discarded_out = [
        {
            "id": th["id"],
            "title": th["title"],
            "gist": th["gist"],
            "turn_indices": th["turn_indices"],
            "source_tokens": th["source_tokens"],
        }
        for th in discarded_threads
    ]

    # Fast path: every thread is discarded -> zero LLM call
    if not kept_threads:
        return {
            "sections": [],
            "discarded": discarded_out,
            "summary_markdown": "",
            "tokens_before": tokens_before,
            "tokens_after": 0,
            "saved_tokens": tokens_before,
            "saved_percent": 100.0 if tokens_before > 0 else 0.0,
            "covered_message_ids": covered_message_ids,
            "exact": bool(context_usage.get("exact", False)),
        }

    # Collect ONLY turns needed for non-discarded threads (drop turns appearing ONLY in discard threads)
    kept_turn_indices = sorted(
        {i for th in kept_threads for i in th["turn_indices"] if i in turn_by_idx}
    )
    if not kept_turn_indices and active_turns:
        kept_turn_indices = [int(t["turn_index"]) for t in active_turns]

    kept_turns = [turn_by_idx[i] for i in kept_turn_indices]
    max_prompt_tokens = max(256, int(n_ctx * 0.65))
    prompt_overhead = 700 if max_prompt_tokens > 1100 else int(max_prompt_tokens * 0.35)
    transcript_budget = max(200, max_prompt_tokens - prompt_overhead)
    transcript = await _fit_transcript(kept_turns, transcript_budget, conv)

    q_lookup: dict[str, str] = {}
    for q in questions or []:
        if isinstance(q, dict) and q.get("id") and q.get("question"):
            q_lookup[str(q["id"])] = str(q["question"]).strip()

    answer_lines: list[str] = []
    for k, v in (answers or {}).items():
        val = str(v or "").strip()
        if not val:
            continue
        q_label = q_lookup.get(str(k), str(k))
        answer_lines.append(f"- Q ({q_label}): {val}")

    thread_plan_lines = [
        f"- id={th['id']} | title={json.dumps(th['title'])} | level={th['level']} | turns={th['turn_indices']}"
        for th in kept_threads
    ]

    discard_exclusion_lines = [
        f"- {th['title']}: {th['gist']}" if th["gist"] else f"- {th['title']}"
        for th in discarded_threads
    ]

    system_msg = (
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

    prompt_parts = [
        "Kept Topic Threads & Requested Fidelity Levels:",
        "\n".join(thread_plan_lines),
    ]
    if discard_exclusion_lines:
        prompt_parts.append(
            "Discarded Topics (MUST EXCLUDE even if partially present in shared turns):\n"
            + "\n".join(discard_exclusion_lines)
        )
    if answer_lines:
        prompt_parts.append("User Answers to Clarifying Questions:\n" + "\n".join(answer_lines))
    if custom_instructions and custom_instructions.strip():
        prompt_parts.append(f"Extra User Instructions:\n{custom_instructions.strip()}")
    prompt_parts.append("Relevant Conversation Transcript:\n" + transcript)
    prompt_parts.append(
        'Respond with JSON ONLY matching:\n{"sections": [{"id": "t1", "title": "Topic Title", "level": "preserve_intent", "content": "..."}]}'
    )

    out_max_tokens = min(4096, max(1024, int(n_ctx * 0.25)))
    raw = await chat_completion_once(
        [
            {"role": "system", "content": system_msg},
            {"role": "user", "content": "\n\n".join(prompt_parts)},
        ],
        temperature=0.2,
        max_tokens=out_max_tokens,
        enable_thinking=False,
        wait_seconds=COMPACT_WAIT_SECONDS,
    )

    parsed = _extract_json_object(raw)
    kept_by_id = {th["id"]: th for th in kept_threads}
    kept_by_title = {th["title"].lower(): th for th in kept_threads}

    sections_out: list[dict[str, Any]] = []
    seen_sec_ids: set[str] = set()

    raw_sections = parsed.get("sections") if isinstance(parsed, dict) else None
    if isinstance(raw_sections, list):
        for idx, item in enumerate(raw_sections, start=1):
            if not isinstance(item, dict):
                continue
            sid = str(item.get("id") or "").strip()
            title = str(item.get("title") or "").strip()
            content = str(item.get("content") or "").strip()
            if not content:
                continue

            matched = kept_by_id.get(sid) or kept_by_title.get(title.lower())
            if matched:
                level = matched["level"]
                sid = matched["id"]
                title = title or matched["title"]
            else:
                level = normalize_fidelity_level(item.get("level"), "standard")
                if level == "discard":
                    continue
                sid = sid or f"s{idx}"
                title = title or f"Compacted Section {idx}"

            if sid in seen_sec_ids:
                sid = f"{sid}_{idx}"
            seen_sec_ids.add(sid)

            sections_out.append(
                {
                    "id": sid,
                    "title": title,
                    "level": level,
                    "content": content,
                }
            )

    if not sections_out:
        # Fallback if model emitted Markdown instead of JSON
        cleaned_raw = re.sub(r"<think>[\s\S]*?</think>", "", raw or "").strip()
        if cleaned_raw:
            fallback_level = kept_threads[0]["level"]
            sections_out.append(
                {
                    "id": kept_threads[0]["id"],
                    "title": kept_threads[0]["title"] if len(kept_threads) == 1 else "Compacted Memory",
                    "level": fallback_level,
                    "content": cleaned_raw,
                }
            )
        else:
            for th in kept_threads:
                sections_out.append(
                    {
                        "id": th["id"],
                        "title": th["title"],
                        "level": th["level"],
                        "content": th["gist"] or f"Retained topic: {th['title']}.",
                    }
                )

    summary_markdown = assemble_summary_markdown(sections_out)
    memory_system_text = format_compacted_memory_system_text(summary_markdown)

    tok_inputs = [sec["content"] for sec in sections_out] + [memory_system_text]
    tok_counts, exact = await tokenize_texts(tok_inputs)
    for idx, sec in enumerate(sections_out):
        sec["tokens"] = tok_counts[idx]

    tokens_after = tok_counts[-1] if summary_markdown else 0
    saved_tokens = tokens_before - tokens_after
    saved_percent = round((saved_tokens / tokens_before) * 100, 1) if tokens_before > 0 else 0.0

    return {
        "sections": sections_out,
        "discarded": discarded_out,
        "summary_markdown": summary_markdown,
        "tokens_before": tokens_before,
        "tokens_after": tokens_after,
        "saved_tokens": saved_tokens,
        "saved_percent": saved_percent,
        "covered_message_ids": covered_message_ids,
        "exact": bool(exact),
    }
