from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from .. import database as db
from .. import harness_settings
from ..config import TOOL_GROUPS
from .common import EFFORT_PATTERN, conv_or_404, errors_as, presets_list

router = APIRouter()


class ChatParamsReq(BaseModel):
    preset: str
    system_prompt: str
    enabled_tools: list[str] = Field(default_factory=list, max_length=32)
    temperature: float = Field(ge=0, le=2)
    top_p: float = Field(ge=0, le=1)
    top_k: int = Field(ge=0, le=1000)
    min_p: float = Field(ge=0, le=1)
    presence_penalty: float = Field(ge=-2, le=2)
    max_tokens: int = Field(default=0, ge=0, le=1048576)
    enable_thinking: bool
    reasoning_effort: str = Field(default="high", pattern=EFFORT_PATTERN)
    max_tool_steps: int = Field(ge=1, le=50)


class HarnessSettingsReq(BaseModel):
    changes: dict[str, Any]


class SavePresetReq(BaseModel):
    name: str
    conversation_id: str | None = None
    params: ChatParamsReq | None = None


async def _change_response(change: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"change": harness_settings.card_for_ui(change)}
    if change.get("conversation_id"):
        conv = await db.get_conversation(change["conversation_id"])
        if conv:
            out["chat"] = await harness_settings.chat_snapshot(conv)
    out["harness_settings"] = await harness_settings.harness_snapshot()
    out["presets"] = await presets_list()
    return out


@router.put("/api/conversations/{conv_id}/params")
async def api_save_chat_params(conv_id: str, req: ChatParamsReq):
    await conv_or_404(conv_id)
    snap = req.model_dump()
    snap["preset"] = (await harness_settings.get_preset(req.preset))["id"]
    known = {g["id"] for g in TOOL_GROUPS}
    snap["enabled_tools"] = [t for t in dict.fromkeys(req.enabled_tools) if t in known]
    await harness_settings.save_chat_snapshot(conv_id, snap)
    return {"ok": True}


@router.get("/api/settings/changes")
async def api_list_setting_changes(conversation_id: str | None = None, limit: int = Query(default=30, ge=1, le=200)):
    changes = await db.list_setting_changes(conversation_id, limit)
    return {"changes": [harness_settings.card_for_ui(c) for c in changes]}


@router.get("/api/settings/changes/{change_id}")
async def api_get_setting_change(change_id: str):
    change = await db.get_setting_change(change_id)
    if not change:
        raise HTTPException(status_code=404, detail="Change not found")
    return {"change": harness_settings.card_for_ui(change)}


@router.post("/api/settings/changes/{change_id}/{action}")
async def api_setting_change_action(change_id: str, action: str):
    handlers = {"apply": harness_settings.apply, "dismiss": harness_settings.dismiss, "undo": harness_settings.undo}
    if action not in handlers:
        raise HTTPException(status_code=404, detail="Unknown action")
    with errors_as({harness_settings.SettingError: 409}):
        change = await handlers[action](change_id)
    return await _change_response(change)


@router.post("/api/settings/harness")
async def api_change_harness_settings(req: HarnessSettingsReq):
    result = await harness_settings.propose(None, req.changes, source="user")
    if result["errors"]:
        raise HTTPException(status_code=400, detail="; ".join(result["errors"]))
    if not result["change"]:
        return {"change": None, "harness_settings": await harness_settings.harness_snapshot()}
    return await _change_response(result["change"])


@router.post("/api/presets")
async def api_save_preset(req: SavePresetReq):
    with errors_as({harness_settings.SettingError: 400}):
        result = await harness_settings.save_preset(
            req.conversation_id,
            req.name,
            source="user",
            snapshot=req.params.model_dump() if req.params else None,
        )
    return await _change_response(result["change"])


@router.delete("/api/presets/{preset_id}")
async def api_delete_preset(preset_id: str):
    change = await harness_settings.delete_preset(preset_id)
    if not change:
        raise HTTPException(status_code=404, detail="Custom preset not found")
    return {"presets": await presets_list(), "change_id": change["id"]}
