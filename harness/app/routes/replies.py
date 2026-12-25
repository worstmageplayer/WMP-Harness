from contextlib import contextmanager
from typing import Any, Iterator, Literal, NamedTuple

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .. import database as db
from .. import harness_settings, history, runs
from ..agent import AgentTurn
from ..config import MAX_TOOL_STEPS, get_runtime_config
from ..llm_client import get_llama_status, nearest_effort
from ..tools import event_read_private_files, get_enabled_tool_schemas
from .common import EFFORT_PATTERN, AttachmentItem, conv_or_404, errors_as, event_stream, refuse_while_comparing

router = APIRouter()

GENERATION_FIELDS = (
    "temperature",
    "top_p",
    "top_k",
    "min_p",
    "presence_penalty",
    "max_tokens",
    "enable_thinking",
    "reasoning_effort",
)


class GenerationParams(BaseModel):
    preset: str = "thinking"
    system_prompt: str | None = None
    enabled_tools: list[str] = Field(default_factory=list)
    temperature: float | None = None
    top_p: float | None = None
    top_k: int | None = None
    min_p: float | None = None
    presence_penalty: float | None = None
    max_tokens: int | None = None
    enable_thinking: bool | None = None
    reasoning_effort: str | None = Field(default=None, pattern=EFFORT_PATTERN)
    max_tool_steps: int | None = Field(default=None, ge=1, le=50)


class ChatRequest(GenerationParams):
    message: str
    attachments: list[AttachmentItem] = Field(default_factory=list)


class WebAnswerReq(BaseModel):
    id: str
    answer: Literal["once", "chat", "no"]


class TurnSettings(NamedTuple):
    preset: dict[str, Any]
    system_prompt: str
    gen: dict[str, Any]
    step_limit: int


async def _turn_settings(conv: dict[str, Any], req: GenerationParams) -> TurnSettings:
    preset = await harness_settings.get_preset(req.preset)
    asked = {name: getattr(req, name) for name in GENERATION_FIELDS}
    return TurnSettings(
        preset=preset,
        system_prompt=req.system_prompt if req.system_prompt is not None else conv["system_prompt"],
        gen={name: preset[name] if value is None else value for name, value in asked.items()},
        step_limit=int(req.max_tool_steps or preset.get("max_tool_steps") or MAX_TOOL_STEPS),
    )


def _tool_context(conv: dict[str, Any], req: GenerationParams, turn: TurnSettings) -> dict[str, Any]:
    messages = conv.get("messages") or []
    attached = any(m.get("attachments") for m in messages)
    past = [event for m in messages for event in m.get("tool_events") or []]
    return {
        "conv_id": conv["id"],
        "untrusted_input": attached or any(harness_settings.taints(event["name"]) for event in past),
        "private_input": attached or any(event_read_private_files(event) for event in past),
        "events": [],
        "preset": req.preset,
        "preset_name": harness_settings.preset_label(turn.preset),
        "gen": turn.gen,
        "step_limit": turn.step_limit,
        "enabled_tools": list(req.enabled_tools),
        "compacted": bool(conv.get("active_compaction")),
        "message_count": len(messages),
    }


def _image_token_count(conv: dict[str, Any]) -> int:
    covered = set((conv.get("active_compaction") or {}).get("covered_message_ids") or [])
    return sum(
        history.image_tokens(attachment)
        for m in conv.get("messages") or []
        if m["id"] not in covered
        for attachment in m.get("attachments") or []
        if history.is_image(attachment)
    )


@contextmanager
def _claimed_run(conv_id: str) -> Iterator[runs.Run]:
    refuse_while_comparing()
    with errors_as({runs.RunBusyError: 409}):
        run = runs.claim(conv_id)
    try:
        yield run
    finally:
        if run.task is None:
            run.finish()


async def _start_turn(
    run: runs.Run,
    conv: dict[str, Any],
    req: GenerationParams,
    turn: TurnSettings,
    continuation: dict[str, Any] | None = None,
) -> StreamingResponse:
    llama = await get_llama_status()
    vision = bool(llama.get("vision")) or llama.get("state") != "ready"
    effort = nearest_effort(turn.gen.pop("reasoning_effort", None), llama.get("thinking_levels") or [])
    if effort and turn.gen["enable_thinking"]:
        turn.gen["reasoning_effort"] = effort
    agent_turn = AgentTurn(
        run,
        llm_messages=history.build_history(conv, turn.system_prompt, run.message_id, vision),
        tool_schemas=get_enabled_tool_schemas(req.enabled_tools),
        tool_context=_tool_context(conv, req, turn),
        gen=turn.gen,
        step_limit=turn.step_limit,
        n_ctx=int(llama.get("n_ctx") or get_runtime_config()["ctx_size"]),
        image_token_count=_image_token_count(conv) if vision else 0,
        continuation=continuation,
    )
    runs.start(run, agent_turn.events())
    return event_stream(run.follow())


def _first_title(req: ChatRequest) -> str:
    seed = req.message.strip() or (req.attachments[0].name if req.attachments else "")
    return " ".join(seed.split())[:52]


@router.post("/api/conversations/{conv_id}/chat")
async def api_chat(conv_id: str, req: ChatRequest):
    await conv_or_404(conv_id)
    if not req.message.strip() and not req.attachments:
        raise HTTPException(status_code=400, detail="Message or attachment is required")

    with _claimed_run(conv_id) as run:
        conv = await conv_or_404(conv_id)
        turn = await _turn_settings(conv, req)
        preset_id = turn.preset["id"]
        await harness_settings.save_chat_snapshot(
            conv_id,
            {
                **turn.gen,
                "max_tool_steps": turn.step_limit,
                "preset": preset_id,
                "enabled_tools": list(req.enabled_tools),
                "system_prompt": turn.system_prompt,
            },
        )

        is_new = conv.get("title_state") == "pending" and not conv.get("messages")
        title = _first_title(req) if is_new else None
        if title or not is_new:
            await db.update_conversation(conv_id, title=title, preset=preset_id, system_prompt=turn.system_prompt)

        attachments = [a.model_dump(exclude_none=True) for a in req.attachments]
        user_message = await db.add_message(conv_id, "user", req.message, attachments=attachments)
        conv["messages"] = [*(conv.get("messages") or []), user_message]
        return await _start_turn(run, conv, req, turn)


@router.post("/api/conversations/{conv_id}/messages/{message_id}/continue")
async def api_continue(conv_id: str, message_id: str, req: GenerationParams):
    await conv_or_404(conv_id)
    with _claimed_run(conv_id) as run:
        conv = await conv_or_404(conv_id)
        messages = conv.get("messages") or []
        if not messages or messages[-1]["id"] != message_id or messages[-1]["role"] != "assistant":
            raise HTTPException(status_code=409, detail="Only the latest assistant message can be continued")
        continuation = await db.get_message_continuation(conv_id, message_id)
        if not continuation:
            raise HTTPException(status_code=409, detail="This message finished normally; nothing to continue")

        turn = await _turn_settings(conv, req)
        run.message_id = message_id
        run.base = messages[-1]
        return await _start_turn(run, conv, req, turn, continuation)


@router.get("/api/conversations/{conv_id}/stream")
async def api_follow_reply(conv_id: str):
    run = runs.get(conv_id)
    if run is None:
        raise HTTPException(status_code=404, detail="No reply is running in this chat")
    return event_stream(run.follow())


@router.post("/api/conversations/{conv_id}/stop")
async def api_stop_reply(conv_id: str):
    return {"stopped": await runs.stop(conv_id)}


@router.post("/api/conversations/{conv_id}/web-answer")
async def api_web_answer(conv_id: str, req: WebAnswerReq):
    run = runs.get(conv_id)
    if run is None or not run.answer(req.id, req.answer):
        raise HTTPException(status_code=409, detail="This request isn't waiting any more")
    return {"answer": req.answer}
