import re
from typing import Any

from .llm_client import chat_completion_once

TITLE_MAX_CHARS = 60
TITLE_MAX_TOKENS = 24
_USER_CHARS = 2000
_ASSISTANT_CHARS = 1500

TITLE_SYSTEM_PROMPT = (
    "You name chat conversations. Reply with only a short title of 2 to 6 words that says "
    "what the conversation is about. Use the user's language. No quotes, no emoji, no "
    "trailing punctuation, no prefix like 'Title:'."
)


def _clip(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def first_exchange(messages: list[dict[str, Any]]) -> tuple[str, str] | None:
    user_text: str | None = None
    for m in messages:
        role = m.get("role")
        if role == "user" and user_text is None:
            content = (m.get("content") or "").strip()
            if not content and m.get("attachments"):
                names = ", ".join(a.get("name", "file") for a in m["attachments"])
                content = f"[Attached: {names}]"
            user_text = content
        elif role == "assistant" and user_text is not None:
            return user_text, (m.get("content") or "").strip()
    return None


def build_title_messages(user_text: str, assistant_text: str) -> list[dict[str, str]]:
    convo = f"User: {_clip(user_text, _USER_CHARS)}"
    if assistant_text:
        convo += f"\n\nAssistant: {_clip(assistant_text, _ASSISTANT_CHARS)}"
    return [
        {"role": "system", "content": TITLE_SYSTEM_PROMPT},
        {"role": "user", "content": f"{convo}\n\nWrite the title for this conversation."},
    ]


def clean_title(raw: str) -> str:
    text = re.sub(r"<think>[\s\S]*?(</think>|$)", "", raw or "")
    line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    line = re.sub(r"^(#+\s*|[-*]\s+)", "", line)
    line = re.sub(r"^\**\s*title\s*\**\s*:\s*", "", line, flags=re.IGNORECASE)
    line = line.replace("**", "").replace("__", "").replace("`", "")
    line = line.strip().strip("\"'“”‘’«»").strip()
    line = re.sub(r"[\s.,;:!。]+$", "", line)
    line = " ".join(line.split())
    if len(line) > TITLE_MAX_CHARS:
        cut = line[:TITLE_MAX_CHARS]
        space = cut.rfind(" ")
        line = (cut[:space] if space >= TITLE_MAX_CHARS // 2 else cut).rstrip(" ,;:-")
    return line


async def generate_title(user_text: str, assistant_text: str) -> str:
    raw = await chat_completion_once(
        build_title_messages(user_text, assistant_text),
        temperature=0.3,
        max_tokens=TITLE_MAX_TOKENS,
        enable_thinking=False,
    )
    return clean_title(raw)
