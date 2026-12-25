import json
import logging
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from .. import activity, compare, harness_settings, runs, trash
from .. import database as db
from ..chat_titles import first_exchange, generate_title
from ..config import get_runtime_config
from .common import conv_or_404, errors_as

logger = logging.getLogger(__name__)

router = APIRouter()

_titles_in_flight: set[str] = set()


class CreateConversationReq(BaseModel):
    title: str = "New Chat"
    preset: str = "thinking"
    system_prompt: str | None = None


class UpdateConversationReq(BaseModel):
    title: str | None = None
    preset: str | None = None
    system_prompt: str | None = None


@router.get("/api/conversations")
async def api_list_conversations():
    return {"conversations": await db.list_conversations()}


@router.post("/api/conversations")
async def api_create_conversation(req: CreateConversationReq):
    preset = await harness_settings.get_preset(req.preset)
    return await db.create_conversation(
        title=req.title,
        preset=preset["id"],
        system_prompt=req.system_prompt if req.system_prompt is not None else preset["system_prompt"],
    )


def _change_ids(messages: list[dict[str, Any]]) -> list[str]:
    ids: dict[str, None] = {}
    for msg in messages:
        for event in msg.get("tool_events") or []:
            if event.get("name") not in ("change_settings", "save_preset"):
                continue
            try:
                change_id = json.loads(event.get("result") or "{}").get("change_id")
            except (json.JSONDecodeError, AttributeError):
                continue
            if change_id:
                ids[change_id] = None
    return list(ids)


async def _change_cards(messages: list[dict[str, Any]]) -> dict[str, Any]:
    changes = {change_id: await db.get_setting_change(change_id) for change_id in _change_ids(messages)}
    return {change_id: harness_settings.card_for_ui(change) for change_id, change in changes.items() if change}


def _before_run(msg: dict[str, Any], run: runs.Run) -> dict[str, Any]:
    empty = {**msg, "content": "", "thinking": "", "tool_events": [], "metrics": {}}
    return {**(run.base or empty), "truncated": False}


@router.get("/api/conversations/{conv_id}")
async def api_get_conversation(conv_id: str):
    conv = await conv_or_404(conv_id)
    messages = conv.get("messages") or []
    conv["setting_changes"] = await _change_cards(messages)
    run = runs.get(conv_id)
    conv["running"] = run is not None and run.message_id is not None
    if conv["running"]:
        conv["messages"] = [_before_run(m, run) if m["id"] == run.message_id else m for m in messages]
    return conv


@router.patch("/api/conversations/{conv_id}")
async def api_update_conversation(conv_id: str, req: UpdateConversationReq):
    conv = await db.update_conversation(
        conv_id,
        title=req.title,
        title_state="manual" if req.title is not None else None,
        preset=req.preset,
        system_prompt=req.system_prompt,
    )
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conv


@router.post("/api/conversations/{conv_id}/auto-title")
async def api_auto_title(conv_id: str):
    conv = await conv_or_404(conv_id)
    result = {"title": conv["title"], "title_state": conv.get("title_state"), "generated": False}
    if not await db.get_app_setting("auto_titles", True):
        return result
    if conv.get("title_state") != "pending" or conv_id in _titles_in_flight:
        return result
    if activity.chat_is_running() or compare.is_running():
        return {**result, "busy": True}
    exchange = first_exchange(conv.get("messages") or [])
    if not exchange:
        return result

    _titles_in_flight.add(conv_id)
    try:
        activity.touch()
        title = await generate_title(*exchange)
    except Exception as exc:
        logger.warning("Couldn't name the chat: %s", exc)
        return {**result, "error": str(exc)}
    finally:
        _titles_in_flight.discard(conv_id)

    if not title or not await db.set_auto_title(conv_id, title):
        latest = await db.get_conversation(conv_id)
        if latest:
            result.update(title=latest["title"], title_state=latest.get("title_state"))
        return result
    return {"title": title, "title_state": "auto", "generated": True}


@router.delete("/api/conversations/{conv_id}")
async def api_delete_conversation(conv_id: str):
    await runs.stop(conv_id)
    rows = await db.delete_conversation(conv_id)
    if not rows:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {"deleted": True, "undo": trash.keep(lambda: db.restore_conversation(rows))}


@router.post("/api/undo/{token}")
async def api_undo_delete(token: str):
    try:
        with errors_as({trash.UndoError: 409}):
            await trash.undo(token)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=500, detail=f"Couldn't undo: {exc}")
    return {"ok": True}


@router.get("/api/conversations/{conv_id}/export")
async def api_export_conversation(conv_id: str):
    conv = await conv_or_404(conv_id)
    assistant_label = get_runtime_config().get("model_alias") or "Assistant"
    md = db.export_markdown(conv, assistant_label=assistant_label)
    safe_title = "".join(c if c.isalnum() or c in "-_" else "_" for c in conv["title"])[:40]
    ascii_title = safe_title if safe_title.isascii() and safe_title else conv_id
    names = f"filename=\"{ascii_title}.md\"; filename*=UTF-8''{quote(safe_title or conv_id)}.md"
    return PlainTextResponse(
        content=md,
        media_type="text/markdown",
        headers={"Content-Disposition": f"attachment; {names}"},
    )
