import json
import math
import zlib
from typing import Any

from .file_extract import format_attachment_block
from .llm_client import tokenize_texts

TRIM_ABOVE = 0.75
TRIM_TO = 0.5
_BIG = 600
_CLIPPED_RESULT = 2000
_TRACKED_CHATS = 200

_trimmed: dict[str, set[str]] = {}


def trimmed_keys(conv_id: str) -> set[str]:
    if conv_id not in _trimmed and len(_trimmed) >= _TRACKED_CHATS:
        _trimmed.pop(next(iter(_trimmed)))
    return _trimmed.setdefault(conv_id, set())


def image_tokens(att: dict[str, Any]) -> int:
    width, height = int(att.get("width") or 1024), int(att.get("height") or 1024)
    return max(1, math.ceil(width / 32) * math.ceil(height / 32))


def is_image(att: dict[str, Any]) -> bool:
    return att.get("kind") == "image"


def format_compacted_memory_system_text(summary_markdown: str) -> str:
    cleaned = (summary_markdown or "").strip()
    if not cleaned:
        return ""
    return f"[Compacted Conversation Memory]\n{cleaned}"


def user_content(text: str, attachments: list[dict[str, Any]] | None, vision: bool = True) -> str | list[dict[str, Any]]:
    attachments = attachments or []
    images = [a for a in attachments if is_image(a) and a.get("data")]
    blocks = [format_attachment_block(a["name"], a.get("content") or "") for a in attachments if not is_image(a)]
    if images and not vision:
        blocks.extend(f"[Image attached: {a['name']}. The current model can't see images.]" for a in images)
        images = []
    full = "\n\n".join([*blocks, text] if text else blocks)
    if not images:
        return full
    parts: list[dict[str, Any]] = [{"type": "image_url", "image_url": {"url": a["data"]}} for a in images]
    if full:
        parts.append({"type": "text", "text": full})
    return parts


def replay_assistant(m: dict[str, Any]) -> list[dict[str, Any]]:
    content = m.get("content") or ""
    steps = (m.get("metrics") or {}).get("steps") or []
    if not steps:
        return [{"role": "assistant", "content": content}] if content else []
    events = {ev.get("id"): ev for ev in m.get("tool_events") or []}
    out: list[dict[str, Any]] = []
    answered = False
    for idx, step in enumerate(steps):
        calls = [events[t] for t in step.get("tools") or [] if t in events]
        msg: dict[str, Any] = {"role": "assistant", "content": step.get("note") or None}
        if step.get("thinking"):
            msg["reasoning_content"] = step["thinking"]
        if calls:
            msg["tool_calls"] = [
                {
                    "id": ev["id"],
                    "type": "function",
                    "function": {
                        "name": ev.get("name") or "",
                        "arguments": json.dumps(ev.get("arguments") or {}, ensure_ascii=False),
                    },
                }
                for ev in calls
            ]
        else:
            last = idx == len(steps) - 1
            answered = answered or last
            msg["content"] = content if last else (step.get("note") or "")
        out.append(msg)
        out.extend({"role": "tool", "tool_call_id": ev["id"], "content": ev.get("result") or ""} for ev in calls)
    if content and not answered:
        out.append({"role": "assistant", "content": content})
    return out


def _question_before(messages: list[dict[str, Any]], message_id: str) -> str | None:
    question = None
    for m in messages:
        if m.get("id") == message_id:
            return question
        if m["role"] == "user":
            question = m.get("id")
    return None


def build_history(
    conv: dict[str, Any],
    system_prompt: str,
    stop_at_message_id: str | None = None,
    vision: bool = True,
) -> list[dict[str, Any]]:
    messages = conv.get("messages", [])
    compaction = conv.get("active_compaction") or {}
    covered = set(compaction.get("covered_message_ids") or [])
    memory = format_compacted_memory_system_text(compaction.get("summary_markdown") or "")
    if stop_at_message_id is not None:
        covered.discard(_question_before(messages, stop_at_message_id))

    system = "\n\n".join(part for part in (system_prompt.strip(), memory) if part)
    out: list[dict[str, Any]] = [{"role": "system", "content": system}] if system else []
    for m in messages:
        if stop_at_message_id is not None and m.get("id") == stop_at_message_id:
            break
        if m.get("id") in covered:
            continue
        if m["role"] == "user":
            out.append({"role": "user", "content": user_content(m.get("content", ""), m.get("attachments"), vision)})
        elif m["role"] == "assistant":
            out.extend(replay_assistant(m))
    return out


def _call_args(call: dict[str, Any]) -> str:
    return (call.get("function") or {}).get("arguments") or ""


def message_text(m: dict[str, Any]) -> str:
    content = m.get("content")
    if isinstance(content, list):
        content = "\n".join(p.get("text") or "" for p in content)
    calls = "\n".join(f"{(c.get('function') or {}).get('name')} {_call_args(c)}" for c in m.get("tool_calls") or [])
    return "\n".join(part for part in (m.get("reasoning_content"), content, calls) if part)


def _reasoning_key(m: dict[str, Any]) -> str:
    return f"r:{zlib.crc32((m.get('reasoning_content') or '').encode('utf-8'))}"


def _short_args(raw: str) -> str:
    try:
        args = json.loads(raw)
    except ValueError:
        return "{}"
    if not isinstance(args, dict):
        return "{}"
    return json.dumps(
        {
            k: f"[{len(v):,} characters removed from this old call to save context]" if isinstance(v, str) and len(v) > _BIG else v
            for k, v in args.items()
        },
        ensure_ascii=False,
    )


def _clip_middle(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n[... {len(text) - limit:,} characters removed to save context ...]\n{text[-half:]}"


def apply_trim(messages: list[dict[str, Any]], keys: set[str]) -> list[dict[str, Any]]:
    if not keys:
        return messages
    names = {c.get("id"): (c.get("function") or {}).get("name") for m in messages for c in m.get("tool_calls") or []}
    out = []
    for m in messages:
        if m["role"] == "tool":
            tid, text = m.get("tool_call_id"), m.get("content") or ""
            if f"t:{tid}" in keys:
                m = {
                    **m,
                    "content": f"[Old {names.get(tid) or 'tool'} result removed to save context: {len(text):,} characters. "
                    "Call the tool again if you need it.]",
                }
            elif f"c:{tid}" in keys:
                m = {**m, "content": _clip_middle(text, _CLIPPED_RESULT)}
        elif m["role"] == "assistant":
            if m.get("reasoning_content") and _reasoning_key(m) in keys:
                m = {k: v for k, v in m.items() if k != "reasoning_content"}
            if any(f"a:{c.get('id')}" in keys for c in m.get("tool_calls") or []):
                m = {
                    **m,
                    "tool_calls": [
                        {**c, "function": {**c["function"], "arguments": _short_args(_call_args(c))}}
                        if f"a:{c.get('id')}" in keys
                        else c
                        for c in m["tool_calls"]
                    ],
                }
        out.append(m)
    return out


def _trim_order(messages: list[dict[str, Any]]) -> list[tuple[str, int]]:
    assistants = [i for i, m in enumerate(messages) if m["role"] == "assistant"]
    with_calls = [i for i in assistants if messages[i].get("tool_calls")]
    last_call = with_calls[-1] if with_calls else len(messages)
    recent = assistants[-2] if len(assistants) > 1 else -1
    results, reasoning, args, latest = [], [], [], []
    for i, m in enumerate(messages):
        if m["role"] == "tool" and len(m.get("content") or "") > _BIG:
            tid, size = m.get("tool_call_id"), len(m["content"])
            if i < last_call:
                results.append((f"t:{tid}", size - 120))
            elif size > _CLIPPED_RESULT:
                latest.append((f"c:{tid}", size - _CLIPPED_RESULT))
        elif m["role"] == "assistant" and i < recent:
            if m.get("reasoning_content"):
                reasoning.append((_reasoning_key(m), len(m["reasoning_content"])))
            for c in m.get("tool_calls") or []:
                saved = len(_call_args(c)) - len(_short_args(_call_args(c)))
                if saved > 0:
                    args.append((f"a:{c.get('id')}", saved))
    return results + reasoning + args + latest


async def fit_to_context(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    n_ctx: int,
    keys: set[str],
    images: int = 0,
) -> list[dict[str, Any]]:
    fitted = apply_trim(messages, keys)
    text = "\n".join([json.dumps(tools, ensure_ascii=False) if tools else "", *(message_text(m) for m in fitted)])
    if n_ctx <= 0 or len(text) / 2 + images < n_ctx * TRIM_ABOVE:
        return fitted
    counts, _ = await tokenize_texts([text])
    used = counts[0] + images + 8 * len(fitted)
    if used <= n_ctx * TRIM_ABOVE:
        return fitted
    per_char = counts[0] / max(1, len(text))
    for key, chars in _trim_order(messages):
        if used <= n_ctx * TRIM_TO:
            break
        if key in keys:
            continue
        keys.add(key)
        used -= chars * per_char
    return apply_trim(messages, keys)
