import asyncio
import json
import os
import signal
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncGenerator

import psutil
from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import database as db
from . import harness_settings, sandbox
from .chat_titles import first_exchange, generate_title
from .config import MAX_TOOL_STEPS, PID_FILE, get_runtime_config
from .context_compactor import (
    analyze_conversation_threads,
    assemble_summary_markdown,
    compute_context_usage,
    format_compacted_memory_system_text,
    generate_compaction_preview,
    normalize_fidelity_level,
)
from .docker_control import (
    estimate_max_context,
    get_container_status,
    get_download_progress,
    get_models_catalog,
    read_env_settings,
    restart_llama,
    start_llama,
    stop_llama,
    stream_llama_logs,
    switch_model,
    validate_quant_name,
    validate_repo_name,
    write_env_settings,
)
from .llm_client import get_llama_status, stream_chat_completion, tokenize_texts
from .file_extract import MAX_UPLOAD_BYTES, extract_text_from_bytes, format_attachment_block
from .system_monitor import (
    ProtectedProcessError,
    get_gpu_telemetry,
    get_processes,
    get_telemetry,
    terminate_pids,
)
from .tools import (
    TOOL_GROUPS,
    execute_tool,
    get_enabled_tool_schemas,
    list_workspace_files,
    safe_workspace_path,
)

STATIC_DIR = Path(__file__).parent / "static"

# Idle Auto-Stop tracking
_last_activity_ts: float = time.monotonic()
_active_chats: int = 0
_idle_monitor_task: asyncio.Task[None] | None = None


def _touch_activity() -> None:
    global _last_activity_ts
    _last_activity_ts = time.monotonic()


async def _idle_auto_stop_loop() -> None:
    while True:
        try:
            await asyncio.sleep(30.0)
            cfg = get_runtime_config()
            idle_mins = int(cfg.get("idle_stop_minutes", 0) or 0)
            if idle_mins <= 0 or _active_chats > 0:
                continue
            elapsed = time.monotonic() - _last_activity_ts
            if elapsed >= idle_mins * 60:
                docker_st = await get_container_status()
                if docker_st.get("running"):
                    await stop_llama()
                    _touch_activity()
        except asyncio.CancelledError:
            break
        except Exception:
            # Never crash the background watcher on transient errors
            continue


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _idle_monitor_task
    await db.init_db()
    _touch_activity()
    _idle_monitor_task = asyncio.create_task(_idle_auto_stop_loop())
    try:
        yield
    finally:
        if _idle_monitor_task is not None:
            _idle_monitor_task.cancel()
            try:
                await _idle_monitor_task
            except asyncio.CancelledError:
                pass


app = FastAPI(title="WMP Harness", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ---------------------------------------------------------------------------
# Request Schemas
# ---------------------------------------------------------------------------
class CreateConversationReq(BaseModel):
    title: str = "New Chat"
    preset: str = "thinking"
    system_prompt: str | None = None


class UpdateConversationReq(BaseModel):
    title: str | None = None
    preset: str | None = None
    system_prompt: str | None = None


class AttachmentItem(BaseModel):
    name: str
    content: str
    kind: str | None = None
    size: int | None = None
    pages: int | None = None
    truncated: bool = False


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
    max_tool_steps: int | None = Field(default=None, ge=1, le=50)


class ChatRequest(GenerationParams):
    message: str
    attachments: list[AttachmentItem] = Field(default_factory=list)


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
    max_tool_steps: int = Field(ge=1, le=50)


class HarnessSettingsReq(BaseModel):
    changes: dict[str, Any]


class SavePresetReq(BaseModel):
    name: str
    conversation_id: str | None = None
    params: ChatParamsReq | None = None


class UpdateSettingsReq(BaseModel):
    MODEL_QUANT: str | None = None
    CTX_SIZE: int | None = None
    VRAM_FIT_TARGET_MIB: int | None = None
    CPU_THREADS: int | None = None
    MODEL_ALIAS: str | None = None
    MODEL_REPO: str | None = None
    IDLE_STOP_MINUTES: int | None = None
    LLAMA_EXTRA_ARGS: str | None = None
    apply_restart: bool = False


class KillProcessReq(BaseModel):
    pids: list[int] = Field(default_factory=list)
    force: bool = False


class SwitchModelReq(BaseModel):
    quant: str
    model_repo: str | None = None
    model_alias: str | None = None


class WhitelistCheckReq(BaseModel):
    path: str


class WhitelistAddReq(BaseModel):
    path: str
    confirm_risky: bool = False


class WorkbenchPruneReq(BaseModel):
    all: bool = False
    repo_name: str | None = None


class MergeHandoffReq(BaseModel):
    confirm: bool = False
    allow_dirty: bool = False


class ContextUsageReq(BaseModel):
    system_prompt: str | None = None
    enabled_tools: list[str] = Field(default_factory=list)
    draft_text: str = ""
    draft_attachments: list[AttachmentItem] = Field(default_factory=list)


class CompactAnalyzeReq(BaseModel):
    system_prompt: str | None = None
    enabled_tools: list[str] = Field(default_factory=list)
    draft_text: str = ""
    draft_attachments: list[AttachmentItem] = Field(default_factory=list)
    custom_instructions: str = ""


class CompactThreadSelection(BaseModel):
    id: str
    title: str
    gist: str = ""
    turn_indices: list[int] = Field(default_factory=list)
    level: str = "standard"
    source_tokens: int | None = None


class CompactPreviewReq(BaseModel):
    threads: list[CompactThreadSelection] = Field(default_factory=list)
    answers: dict[str, str] = Field(default_factory=dict)
    questions: list[dict[str, Any]] = Field(default_factory=list)
    custom_instructions: str = ""
    system_prompt: str | None = None
    enabled_tools: list[str] = Field(default_factory=list)


class CompactSectionInput(BaseModel):
    id: str = ""
    title: str
    level: str = "standard"
    content: str = ""


class CompactApplyReq(BaseModel):
    sections: list[CompactSectionInput] = Field(default_factory=list)
    discarded: list[dict[str, Any]] = Field(default_factory=list)
    covered_message_ids: list[str] | None = None
    summary_markdown: str | None = None
    tokens_before: int | None = None
    system_prompt: str | None = None
    enabled_tools: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# UI & Status Routes
# ---------------------------------------------------------------------------
@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/status")
async def api_status():
    cfg = get_runtime_config()
    llama, docker, gpu, models, sandbox_summary = await asyncio.gather(
        get_llama_status(),
        get_container_status(),
        get_gpu_telemetry(),
        asyncio.to_thread(get_models_catalog),
        asyncio.to_thread(sandbox.get_sandbox_summary),
    )

    # Clarify offline state when Docker reports llama-server is stopped/not created
    download: dict[str, Any] | None = None
    if llama.get("state") != "ready":
        d_state = docker.get("state")
        if d_state in ("exited", "not_created", "created"):
            llama["state"] = "offline"
            llama["detail"] = "llama-server is stopped."
        elif d_state == "docker_unavailable" and llama.get("state") == "loading":
            llama["state"] = "offline"
            llama["detail"] = "llama-server unreachable (Docker daemon unavailable)."
        elif docker.get("running"):
            try:
                prog = await get_download_progress(
                    model_repo=cfg["model_repo"],
                    active_quant=cfg["model_quant"],
                    models_catalog=models,
                )
                if prog.get("active"):
                    download = prog
                    llama["detail"] = prog["summary"]
            except Exception:
                download = None

    mem = psutil.virtual_memory()
    idle_seconds = int(max(0.0, time.monotonic() - _last_activity_ts))
    return {
        "llama": llama,
        "docker": docker,
        "download": download,
        "gpu": gpu,
        "config": {
            "model_repo": cfg["model_repo"],
            "model_quant": cfg["model_quant"],
            "model_alias": cfg["model_alias"],
            "ctx_size": cfg["ctx_size"],
            "vram_fit_target_mib": cfg["vram_fit_target_mib"],
            "cpu_threads": cfg["cpu_threads"],
            "idle_stop_minutes": cfg["idle_stop_minutes"],
            "llama_extra_args": cfg["llama_extra_args"],
            "llama_port": cfg["llama_port"],
            "web_port": cfg["web_port"],
        },
        "idle_stop_minutes": cfg["idle_stop_minutes"],
        "idle_seconds": idle_seconds,
        "system": {
            "ram_total_gb": round(mem.total / (1024**3), 1),
            "ram_used_gb": round(mem.used / (1024**3), 1),
            "ram_percent": mem.percent,
        },
        "presets": list((await harness_settings.all_presets()).values()),
        "harness_settings": await harness_settings.harness_snapshot(),
        "tool_groups": TOOL_GROUPS,
        "workspace_count": len(list_workspace_files()),
        "models": models,
        "sandbox": sandbox_summary,
    }


# ---------------------------------------------------------------------------
# Docker Lifecycle, Live Logs, Settings & Harness Shutdown Routes
# ---------------------------------------------------------------------------
def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@app.get("/api/docker/status")
async def api_docker_status():
    return await get_container_status()


@app.post("/api/docker/start")
async def api_docker_start():
    _touch_activity()
    return await start_llama()


@app.post("/api/docker/stop")
async def api_docker_stop():
    return await stop_llama()


@app.post("/api/docker/restart")
async def api_docker_restart():
    _touch_activity()
    return await restart_llama()


@app.get("/api/docker/logs")
async def api_docker_logs(tail: int = Query(default=200, ge=1, le=2000)):
    async def log_stream() -> AsyncGenerator[str, None]:
        try:
            async for line in stream_llama_logs(tail=tail):
                yield _sse("log", {"line": line})
            yield _sse("done", {"message": "Log stream ended"})
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            yield _sse("error", {"message": str(exc)})

    return StreamingResponse(
        log_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/settings")
async def api_get_settings():
    return {
        "settings": read_env_settings(),
        "max_context": await estimate_max_context(),
        "harness_settings": await harness_settings.harness_snapshot(),
        "presets": list((await harness_settings.all_presets()).values()),
    }


@app.get("/api/settings/max-context")
async def api_get_max_context(
    quant: str | None = None,
    vram_fit_target_mib: int | None = None,
    model_repo: str | None = None,
):
    return await estimate_max_context(
        quant=quant,
        vram_fit_target_mib=vram_fit_target_mib,
        model_repo=model_repo,
    )


@app.post("/api/settings")
async def api_update_settings(req: UpdateSettingsReq):
    updates = req.model_dump(exclude={"apply_restart"}, exclude_none=True)
    try:
        saved = write_env_settings(updates)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    result: dict[str, Any] = {"ok": True, "settings": saved}
    if req.apply_restart:
        _touch_activity()
        result["restart"] = await restart_llama()
    return result


@app.get("/api/models")
async def api_models():
    return await asyncio.to_thread(get_models_catalog)


@app.post("/api/models/switch")
async def api_switch_model(req: SwitchModelReq):
    try:
        validate_quant_name(req.quant)
        if req.model_repo is not None and req.model_repo.strip():
            validate_repo_name(req.model_repo)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    _touch_activity()
    try:
        result = await switch_model(
            quant=req.quant,
            model_repo=req.model_repo,
            model_alias=req.model_alias,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    _touch_activity()
    return result


@app.post("/api/harness/shutdown")
async def api_harness_shutdown():
    # Stop llama-server best-effort without letting a missing Docker daemon hang shutdown
    try:
        docker_st = await asyncio.wait_for(get_container_status(), timeout=3.0)
        if docker_st.get("running"):
            await asyncio.wait_for(stop_llama(), timeout=20.0)
    except Exception:
        pass

    # Clean up .harness.pid if it belongs to this process
    try:
        if PID_FILE.is_file() and PID_FILE.read_text(encoding="utf-8").strip() == str(os.getpid()):
            PID_FILE.unlink(missing_ok=True)
    except OSError:
        pass

    loop = asyncio.get_running_loop()
    loop.call_later(0.25, lambda: os.kill(os.getpid(), signal.SIGTERM))
    return {"status": "shutting_down"}


# ---------------------------------------------------------------------------
# System Telemetry & Process Monitor Routes (Task Manager)
# ---------------------------------------------------------------------------
@app.get("/api/system/telemetry")
async def api_system_telemetry():
    return await get_telemetry()


@app.get("/api/system/processes")
async def api_system_processes(
    grouped: bool = Query(default=True),
    include_system: bool = Query(default=False),
):
    return await get_processes(grouped=grouped, include_system=include_system)


@app.post("/api/system/kill")
async def api_system_kill(req: KillProcessReq):
    if not req.pids:
        raise HTTPException(status_code=400, detail="At least one PID is required.")
    try:
        return await terminate_pids(req.pids, force=req.force)
    except ProtectedProcessError as exc:
        raise HTTPException(
            status_code=403,
            detail={"message": str(exc), "refused": exc.refused},
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ---------------------------------------------------------------------------
# Conversation Routes
# ---------------------------------------------------------------------------
@app.get("/api/conversations")
async def api_list_conversations():
    return {"conversations": await db.list_conversations()}


@app.post("/api/conversations")
async def api_create_conversation(req: CreateConversationReq):
    preset = await harness_settings.get_preset(req.preset)
    return await db.create_conversation(
        title=req.title,
        preset=preset["id"],
        system_prompt=req.system_prompt if req.system_prompt is not None else preset["system_prompt"],
    )


@app.get("/api/conversations/{conv_id}")
async def api_get_conversation(conv_id: str):
    conv = await db.get_conversation(conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    cards: dict[str, Any] = {}
    for msg in conv.get("messages") or []:
        for ev in msg.get("tool_events") or []:
            if ev.get("name") not in ("change_settings", "save_preset"):
                continue
            try:
                change_id = json.loads(ev.get("result") or "{}").get("change_id")
            except (json.JSONDecodeError, AttributeError):
                change_id = None
            if change_id and change_id not in cards:
                change = await db.get_setting_change(change_id)
                if change:
                    cards[change_id] = harness_settings.card_for_ui(change)
    conv["setting_changes"] = cards
    return conv


@app.patch("/api/conversations/{conv_id}")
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


_titles_in_flight: set[str] = set()


@app.put("/api/conversations/{conv_id}/params")
async def api_save_chat_params(conv_id: str, req: ChatParamsReq):
    if not await db.get_conversation(conv_id):
        raise HTTPException(status_code=404, detail="Conversation not found")
    snap = req.model_dump()
    snap["preset"] = (await harness_settings.get_preset(req.preset))["id"]
    known = {g["id"] for g in TOOL_GROUPS}
    snap["enabled_tools"] = [t for t in dict.fromkeys(req.enabled_tools) if t in known]
    await harness_settings.save_chat_snapshot(conv_id, snap)
    return {"ok": True}


def _change_error(exc: Exception) -> HTTPException:
    return HTTPException(status_code=409, detail=str(exc))


@app.get("/api/settings/changes")
async def api_list_setting_changes(conversation_id: str | None = None, limit: int = Query(default=30, ge=1, le=200)):
    changes = await db.list_setting_changes(conversation_id, limit)
    return {"changes": [harness_settings.card_for_ui(c) for c in changes]}


async def _change_response(change: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"change": harness_settings.card_for_ui(change)}
    if change.get("conversation_id"):
        conv = await db.get_conversation(change["conversation_id"])
        if conv:
            out["chat"] = await harness_settings.chat_snapshot(conv)
    out["harness_settings"] = await harness_settings.harness_snapshot()
    out["presets"] = list((await harness_settings.all_presets()).values())
    return out


@app.get("/api/settings/changes/{change_id}")
async def api_get_setting_change(change_id: str):
    change = await db.get_setting_change(change_id)
    if not change:
        raise HTTPException(status_code=404, detail="Change not found")
    return {"change": harness_settings.card_for_ui(change)}


@app.post("/api/settings/changes/{change_id}/{action}")
async def api_setting_change_action(change_id: str, action: str):
    handlers = {"apply": harness_settings.apply, "dismiss": harness_settings.dismiss, "undo": harness_settings.undo}
    if action not in handlers:
        raise HTTPException(status_code=404, detail="Unknown action")
    try:
        change = await handlers[action](change_id)
    except harness_settings.SettingError as exc:
        raise _change_error(exc)
    return await _change_response(change)


@app.post("/api/settings/harness")
async def api_change_harness_settings(req: HarnessSettingsReq):
    result = await harness_settings.propose(None, req.changes, source="user")
    if result["errors"]:
        raise HTTPException(status_code=400, detail="; ".join(result["errors"]))
    if not result["change"]:
        return {"change": None, "harness_settings": await harness_settings.harness_snapshot()}
    return await _change_response(result["change"])


@app.post("/api/presets")
async def api_save_preset(req: SavePresetReq):
    try:
        result = await harness_settings.save_preset(
            req.conversation_id,
            req.name,
            source="user",
            snapshot=req.params.model_dump() if req.params else None,
        )
    except harness_settings.SettingError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return await _change_response(result["change"])


@app.delete("/api/presets/{preset_id}")
async def api_delete_preset(preset_id: str):
    if not await harness_settings.delete_preset(preset_id):
        raise HTTPException(status_code=404, detail="Custom preset not found")
    return {"presets": list((await harness_settings.all_presets()).values())}


@app.post("/api/conversations/{conv_id}/auto-title")
async def api_auto_title(conv_id: str):
    conv = await db.get_conversation(conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    result = {"title": conv["title"], "title_state": conv.get("title_state"), "generated": False}
    if not await db.get_app_setting("auto_titles", True):
        return result
    if conv.get("title_state") != "pending" or conv_id in _titles_in_flight or _active_chats > 0:
        return result
    exchange = first_exchange(conv.get("messages") or [])
    if not exchange:
        return result

    _titles_in_flight.add(conv_id)
    try:
        _touch_activity()
        title = await generate_title(*exchange)
    except Exception as exc:
        return {**result, "error": str(exc)}
    finally:
        _titles_in_flight.discard(conv_id)

    if not title or not await db.set_auto_title(conv_id, title):
        latest = await db.get_conversation(conv_id)
        if latest:
            result.update(title=latest["title"], title_state=latest.get("title_state"))
        return result
    return {"title": title, "title_state": "auto", "generated": True}


@app.delete("/api/conversations/{conv_id}")
async def api_delete_conversation(conv_id: str):
    deleted = await db.delete_conversation(conv_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {"deleted": True}


@app.get("/api/conversations/{conv_id}/export")
async def api_export_conversation(conv_id: str):
    conv = await db.get_conversation(conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    assistant_label = get_runtime_config().get("model_alias") or "Assistant"
    md = db.export_markdown(conv, assistant_label=assistant_label)
    safe_title = "".join(c if c.isalnum() or c in "-_" else "_" for c in conv["title"])[:40]
    return PlainTextResponse(
        content=md,
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="{safe_title or conv_id}.md"'},
    )


# ---------------------------------------------------------------------------
# Context Window Meter & Two-Pass Semantic Thread Compactor Routes
# ---------------------------------------------------------------------------
@app.post("/api/conversations/{conv_id}/context")
async def api_conversation_context(conv_id: str, req: ContextUsageReq | None = None):
    conv = await db.get_conversation(conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")

    req = req or ContextUsageReq()
    tool_schemas = get_enabled_tool_schemas(req.enabled_tools)
    return await compute_context_usage(
        conv,
        system_prompt=req.system_prompt,
        tool_schemas=tool_schemas,
        draft_text=req.draft_text,
        draft_attachments=[a.model_dump() for a in req.draft_attachments],
    )


@app.post("/api/conversations/{conv_id}/compact/analyze")
async def api_compact_analyze(conv_id: str, req: CompactAnalyzeReq | None = None):
    conv = await db.get_conversation(conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")

    req = req or CompactAnalyzeReq()
    tool_schemas = get_enabled_tool_schemas(req.enabled_tools)
    usage = await compute_context_usage(
        conv,
        system_prompt=req.system_prompt,
        tool_schemas=tool_schemas,
        draft_text=req.draft_text,
        draft_attachments=[a.model_dump() for a in req.draft_attachments],
    )
    try:
        analysis = await analyze_conversation_threads(
            usage,
            custom_instructions=req.custom_instructions,
            conv=conv,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    return {**analysis, "context": usage}


@app.post("/api/conversations/{conv_id}/compact/preview")
async def api_compact_preview(conv_id: str, req: CompactPreviewReq):
    conv = await db.get_conversation(conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")

    tool_schemas = get_enabled_tool_schemas(req.enabled_tools)
    usage = await compute_context_usage(
        conv,
        system_prompt=req.system_prompt,
        tool_schemas=tool_schemas,
    )
    try:
        preview = await generate_compaction_preview(
            usage,
            [t.model_dump() for t in req.threads],
            answers=req.answers,
            questions=req.questions,
            custom_instructions=req.custom_instructions,
            conv=conv,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    return {**preview, "context": usage}


@app.post("/api/conversations/{conv_id}/compact/apply")
async def api_compact_apply(conv_id: str, req: CompactApplyReq | None = None):
    conv = await db.get_conversation(conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")

    req = req or CompactApplyReq()
    valid_msg_ids = {m["id"] for m in conv.get("messages", []) if m.get("id")}
    prior_covered = set(
        (conv.get("active_compaction") or {}).get("covered_message_ids") or []
    )

    if req.covered_message_ids is not None:
        covered_ids = [mid for mid in req.covered_message_ids if mid in valid_msg_ids]
    else:
        covered_ids = [
            m["id"]
            for m in conv.get("messages", [])
            if m.get("role") in ("user", "assistant")
            and m.get("id")
            and m["id"] not in prior_covered
        ]

    sections_payload: list[dict[str, Any]] = []
    for idx, sec in enumerate(req.sections, start=1):
        level = normalize_fidelity_level(sec.level, "standard")
        if level == "discard":
            continue
        content = (sec.content or "").strip()
        if not content:
            continue
        sections_payload.append(
            {
                "id": (sec.id or f"s{idx}").strip(),
                "title": (sec.title or f"Section {idx}").strip(),
                "level": level,
                "content": content,
            }
        )

    if req.sections:
        summary_markdown = assemble_summary_markdown(sections_payload)
    elif req.summary_markdown is not None:
        summary_markdown = req.summary_markdown.strip()
    else:
        summary_markdown = ""

    tokens_before = req.tokens_before
    if tokens_before is None:
        pre_usage = await compute_context_usage(
            conv,
            system_prompt=req.system_prompt,
            tool_schemas=get_enabled_tool_schemas(req.enabled_tools),
        )
        tokens_before = sum(int(t.get("tokens") or 0) for t in pre_usage.get("active_turns") or [])

    mem_sys_text = format_compacted_memory_system_text(summary_markdown)
    tok_inputs = [s["content"] for s in sections_payload] + [mem_sys_text]
    tok_counts, exact = await tokenize_texts(tok_inputs)
    for idx, s in enumerate(sections_payload):
        s["tokens"] = tok_counts[idx]
    tokens_after = tok_counts[-1] if summary_markdown else 0

    compaction = await db.save_compaction(
        conv_id,
        summary_markdown=summary_markdown,
        sections=sections_payload,
        discarded=req.discarded,
        covered_message_ids=covered_ids,
        tokens_before=int(tokens_before),
        tokens_after=int(tokens_after),
    )
    updated_conv = await db.get_conversation(conv_id)
    usage = await compute_context_usage(
        updated_conv,
        system_prompt=req.system_prompt,
        tool_schemas=get_enabled_tool_schemas(req.enabled_tools),
    )
    return {
        "ok": True,
        "compaction": compaction,
        "conversation": updated_conv,
        "context": usage,
        "exact": exact,
    }


@app.post("/api/conversations/{conv_id}/compact/undo")
async def api_compact_undo(conv_id: str, req: ContextUsageReq | None = None):
    conv = await db.get_conversation(conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")

    req = req or ContextUsageReq()
    restored = await db.undo_active_compaction(conv_id)
    updated_conv = await db.get_conversation(conv_id)
    usage = await compute_context_usage(
        updated_conv,
        system_prompt=req.system_prompt,
        tool_schemas=get_enabled_tool_schemas(req.enabled_tools),
        draft_text=req.draft_text,
        draft_attachments=[a.model_dump() for a in req.draft_attachments],
    )
    return {
        "ok": True,
        "active_compaction": restored,
        "conversation": updated_conv,
        "context": usage,
    }


# ---------------------------------------------------------------------------
# Proposal Sandbox, Whitelist & Human-Only Handoff Routes
# ---------------------------------------------------------------------------
@app.get("/api/sandbox/status")
async def api_sandbox_status():
    return await asyncio.to_thread(sandbox.get_sandbox_status)


@app.post("/api/sandbox/whitelist/check")
async def api_sandbox_whitelist_check(req: WhitelistCheckReq):
    try:
        return await asyncio.to_thread(sandbox.classify_directory, req.path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/sandbox/whitelist")
async def api_sandbox_whitelist_add(req: WhitelistAddReq):
    try:
        res = await asyncio.to_thread(sandbox.add_allowed_dir, req.path, req.confirm_risky)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if res.get("ok"):
        return res["status"]

    status_code = int(res.pop("status_code", 400))
    res.pop("ok", None)
    reasons = res.get("reasons") or []
    msg = "; ".join(str(r) for r in reasons) or "Directory cannot be added to whitelist."
    res["message"] = msg
    res["detail"] = msg
    return JSONResponse(status_code=status_code, content=res)


@app.delete("/api/sandbox/whitelist")
async def api_sandbox_whitelist_remove(path: str = Query(...)):
    removed = await asyncio.to_thread(sandbox.remove_allowed_dir, path)
    if not removed:
        raise HTTPException(status_code=404, detail="Directory is not in the whitelist.")
    return await asyncio.to_thread(sandbox.get_sandbox_status)


@app.post("/api/sandbox/workbench/prune")
async def api_sandbox_workbench_prune(req: WorkbenchPruneReq):
    try:
        removed = await asyncio.to_thread(sandbox.prune_workbenches, req.all, req.repo_name)
    except sandbox.SandboxPolicyError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    status = await asyncio.to_thread(sandbox.get_sandbox_status)
    return {"removed": removed, "status": status}


@app.get("/api/sandbox/handoff/{repo_name}/diff")
async def api_sandbox_handoff_diff(repo_name: str):
    try:
        return await asyncio.to_thread(sandbox.get_handoff_diff, repo_name)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except sandbox.SandboxPolicyError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/sandbox/handoff/{repo_name}/merge")
async def api_sandbox_handoff_merge(repo_name: str, req: MergeHandoffReq):
    try:
        res = await asyncio.to_thread(
            sandbox.merge_handoff,
            repo_name,
            req.confirm,
            req.allow_dirty,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except sandbox.SandboxPolicyError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    status_code = int(res.pop("status_code", 200))
    if status_code != 200:
        res.setdefault("detail", res.get("message", "Merge failed"))
        return JSONResponse(status_code=status_code, content=res)
    return res


# ---------------------------------------------------------------------------
# Workspace File Routes
# ---------------------------------------------------------------------------
@app.get("/api/workspace/files")
async def api_workspace_files():
    return {"files": list_workspace_files()}


@app.post("/api/attachments/extract")
async def api_extract_attachment(file: UploadFile = File(...)):
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        limit_mb = MAX_UPLOAD_BYTES // (1024 * 1024)
        raise HTTPException(status_code=413, detail=f"File exceeds {limit_mb} MB upload limit")
    try:
        return await asyncio.to_thread(
            extract_text_from_bytes,
            file.filename or "file.txt",
            data,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/workspace/upload")
async def api_workspace_upload(file: UploadFile = File(...)):
    name = Path(file.filename or "uploaded.txt").name
    target = safe_workspace_path(name)
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        limit_mb = MAX_UPLOAD_BYTES // (1024 * 1024)
        raise HTTPException(status_code=413, detail=f"File exceeds {limit_mb} MB upload limit")
    target.write_bytes(data)
    return {"path": name, "size": len(data)}


@app.get("/api/workspace/files/{file_path:path}")
async def api_workspace_download(file_path: str):
    try:
        target = safe_workspace_path(file_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(target, filename=target.name)


@app.delete("/api/workspace/files/{file_path:path}")
async def api_workspace_delete(file_path: str):
    try:
        target = safe_workspace_path(file_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    target.unlink()
    return {"deleted": True}


# ---------------------------------------------------------------------------
# Streaming Agent Harness Chat Endpoint (SSE)
# ---------------------------------------------------------------------------
def _attachment_blocks(attachments: list[dict[str, Any]]) -> str:
    return "\n\n".join(
        format_attachment_block(a["name"], a["content"]) for a in attachments
    )


def _build_history_messages(
    conv: dict[str, Any],
    system_prompt: str,
    stop_at_message_id: str | None = None,
) -> list[dict[str, Any]]:
    llm_msgs: list[dict[str, Any]] = []
    if system_prompt.strip():
        llm_msgs.append({"role": "system", "content": system_prompt.strip()})

    active_compaction = conv.get("active_compaction")
    covered_ids: set[str] = set()
    if active_compaction:
        covered_ids = set(active_compaction.get("covered_message_ids") or [])
        summary_md = (active_compaction.get("summary_markdown") or "").strip()
        if summary_md:
            llm_msgs.append(
                {
                    "role": "system",
                    "content": f"[Compacted Conversation Memory]\n{summary_md}",
                }
            )

    for m in conv.get("messages", []):
        if stop_at_message_id is not None and m.get("id") == stop_at_message_id:
            break
        if m.get("id") in covered_ids:
            continue
        role = m["role"]
        if role not in ("user", "assistant"):
            continue
        content = m.get("content", "")
        if role == "user" and m.get("attachments"):
            att_text = _attachment_blocks(m["attachments"])
            content = f"{att_text}\n\n{content}" if content else att_text
        llm_msgs.append({"role": role, "content": content})
    return llm_msgs


def _build_llm_messages(
    conv: dict[str, Any],
    system_prompt: str,
    user_text: str,
    attachments: list[AttachmentItem],
) -> list[dict[str, Any]]:
    llm_msgs = _build_history_messages(conv, system_prompt)
    final_user = user_text
    if attachments:
        att_text = _attachment_blocks([{"name": a.name, "content": a.content} for a in attachments])
        final_user = f"{att_text}\n\n{user_text}" if user_text else att_text
    llm_msgs.append({"role": "user", "content": final_user})
    return llm_msgs


def _prefill_message(partial: dict[str, Any]) -> dict[str, Any]:
    msg: dict[str, Any] = {"role": "assistant", "content": partial.get("content") or ""}
    if partial.get("thinking"):
        msg["reasoning_content"] = partial["thinking"]
    return msg


def _resolve_generation(req: GenerationParams, preset: dict[str, Any]) -> dict[str, Any]:
    def pick(name: str) -> Any:
        value = getattr(req, name)
        return value if value is not None else preset[name]

    return {
        "temperature": pick("temperature"),
        "top_p": pick("top_p"),
        "top_k": pick("top_k"),
        "min_p": pick("min_p"),
        "presence_penalty": pick("presence_penalty"),
        "max_tokens": pick("max_tokens"),
        "enable_thinking": pick("enable_thinking"),
    }


def _has_attachments(conv: dict[str, Any]) -> bool:
    return any(m.get("attachments") for m in conv.get("messages") or [])


def _tool_context(
    conv: dict[str, Any],
    req: GenerationParams,
    gen: dict[str, Any],
    step_limit: int,
    extra_messages: int = 0,
) -> dict[str, Any]:
    return {
        "conv_id": conv["id"],
        "untrusted_input": bool(conv.get("_untrusted_input")),
        "events": [],
        "preset": req.preset,
        "preset_name": conv.get("_preset_name"),
        "gen": gen,
        "step_limit": step_limit,
        "enabled_tools": list(req.enabled_tools),
        "compacted": bool(conv.get("active_compaction")),
        "message_count": len(conv.get("messages") or []) + extra_messages,
    }


async def _run_agent_turn(
    *,
    conv_id: str,
    llm_messages: list[dict[str, Any]],
    tool_schemas: list[dict[str, Any]],
    step_limit: int,
    gen: dict[str, Any],
    continuation: dict[str, Any] | None = None,
    existing_message_id: str | None = None,
    tool_context: dict[str, Any] | None = None,
) -> AsyncGenerator[str, None]:
    global _active_chats
    _active_chats += 1
    _touch_activity()

    continuation = continuation or {}
    turn_messages: list[dict[str, Any]] = list(continuation.get("turn_messages") or [])
    thinking_parts: list[str] = list(continuation.get("thinking_parts") or [])
    content_parts: list[str] = list(continuation.get("content_parts") or [])
    recorded_tool_events: list[dict[str, Any]] = list(continuation.get("tool_events") or [])
    partial: dict[str, Any] | None = continuation.get("partial")
    start_step = int(continuation.get("step") or 0)
    if tool_context is not None and continuation.get("untrusted_input"):
        tool_context["untrusted_input"] = True
    enable_thinking = gen["enable_thinking"]
    last_metrics: dict[str, Any] = {}
    next_continuation: dict[str, Any] | None = None

    try:
        for step in range(start_step, step_limit + 1):
            yield _sse(
                "status",
                {
                    "text": "Thinking..." if enable_thinking else "Generating...",
                    "step": step + 1,
                },
            )

            prefill = partial
            partial = None
            request_messages = llm_messages + turn_messages
            if prefill:
                request_messages = request_messages + [_prefill_message(prefill)]

            raw_thinking = ""
            raw_content = ""
            finish_reason: str | None = None
            step_tool_calls: list[dict[str, Any]] = []

            async for ev in stream_chat_completion(
                request_messages,
                tools=tool_schemas if (tool_schemas and step < step_limit) else None,
                continue_final_message=bool(prefill),
                **gen,
            ):
                _touch_activity()
                etype = ev["type"]
                if etype == "thinking_delta":
                    yield _sse("thinking_delta", {"text": ev["text"]})
                elif etype == "content_delta":
                    yield _sse("content_delta", {"text": ev["text"]})
                elif etype == "completion_end":
                    raw_thinking = ev.get("raw_thinking", ev["thinking"])
                    raw_content = ev.get("raw_content", ev["content"])
                    finish_reason = ev.get("finish_reason")
                    step_tool_calls = ev["tool_calls"]
                    last_metrics = ev["metrics"]

            if prefill:
                raw_thinking = (prefill.get("thinking") or "") + raw_thinking
                raw_content = (prefill.get("content") or "") + raw_content

            if finish_reason == "length":
                next_continuation = {
                    "turn_messages": turn_messages,
                    "thinking_parts": thinking_parts,
                    "content_parts": content_parts,
                    "tool_events": recorded_tool_events,
                    "partial": {"thinking": raw_thinking, "content": raw_content},
                    "step": step,
                    "untrusted_input": bool(tool_context and tool_context.get("untrusted_input")),
                }
                if raw_thinking.strip():
                    thinking_parts = thinking_parts + [raw_thinking.strip()]
                if raw_content.strip():
                    content_parts = content_parts + [raw_content.strip()]
                break

            if raw_thinking.strip():
                thinking_parts.append(raw_thinking.strip())
            if raw_content.strip():
                content_parts.append(raw_content.strip())

            if not step_tool_calls:
                break

            turn_messages.append(
                {
                    "role": "assistant",
                    "content": raw_content.strip() or None,
                    "tool_calls": step_tool_calls,
                }
            )

            for tc in step_tool_calls:
                fn = tc.get("function") or {}
                tool_name = fn.get("name", "")
                raw_args = fn.get("arguments", "{}")
                try:
                    parsed_args = json.loads(raw_args) if raw_args else {}
                    if not isinstance(parsed_args, dict):
                        parsed_args = {"raw": parsed_args}
                except json.JSONDecodeError:
                    parsed_args = {"raw": raw_args}

                yield _sse(
                    "status",
                    {"text": f"Running tool: {tool_name}...", "step": step + 1},
                )
                yield _sse(
                    "tool_call",
                    {
                        "id": tc["id"],
                        "name": tool_name,
                        "arguments": parsed_args,
                    },
                )

                result_text = await execute_tool(tool_name, parsed_args, tool_context)
                if tool_context is not None:
                    if harness_settings.taints(tool_name):
                        tool_context["untrusted_input"] = True
                    for ev_name, ev_data in tool_context.pop("events", []):
                        yield _sse(ev_name, ev_data)

                event_record = {
                    "id": tc["id"],
                    "name": tool_name,
                    "arguments": parsed_args,
                    "result": result_text,
                }
                recorded_tool_events.append(event_record)
                yield _sse("tool_result", event_record)

                turn_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "content": result_text,
                    }
                )

            if raw_content.strip():
                yield _sse("content_delta", {"text": "\n\n"})

        combined_thinking = "\n\n---\n\n".join(thinking_parts).strip()
        combined_content = "\n\n".join(content_parts).strip()
        truncated = next_continuation is not None
        last_metrics = {**last_metrics, "truncated": truncated}

        if existing_message_id:
            await db.update_message(
                conv_id,
                existing_message_id,
                content=combined_content,
                thinking=combined_thinking,
                tool_events=recorded_tool_events,
                metrics=last_metrics,
                continuation=next_continuation,
            )
            message_id = existing_message_id
        else:
            saved = await db.add_message(
                conv_id,
                "assistant",
                combined_content,
                thinking=combined_thinking,
                tool_events=recorded_tool_events,
                metrics=last_metrics,
                continuation=next_continuation,
            )
            message_id = saved["id"]

        yield _sse("metrics", last_metrics)
        yield _sse(
            "done",
            {"message_id": message_id, "metrics": last_metrics, "truncated": truncated},
        )
    except Exception as exc:
        yield _sse("error", {"message": str(exc)})
    finally:
        _active_chats = max(0, _active_chats - 1)
        _touch_activity()


_SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


@app.post("/api/conversations/{conv_id}/chat")
async def api_chat(conv_id: str, req: ChatRequest):
    conv = await db.get_conversation(conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")

    if not req.message.strip() and not req.attachments:
        raise HTTPException(status_code=400, detail="Message or attachment is required")

    preset = await harness_settings.get_preset(req.preset)
    system_prompt = req.system_prompt if req.system_prompt is not None else conv["system_prompt"]
    gen = _resolve_generation(req, preset)
    step_limit = int(req.max_tool_steps or preset.get("max_tool_steps") or MAX_TOOL_STEPS)
    await harness_settings.save_chat_snapshot(
        conv_id,
        {
            **{k: gen[k] for k in gen},
            "max_tool_steps": step_limit,
            "preset": preset["id"],
            "enabled_tools": list(req.enabled_tools),
            "system_prompt": system_prompt,
        },
    )

    if conv.get("title_state") == "pending" and not conv.get("messages"):
        seed = req.message.strip() or (req.attachments[0].name if req.attachments else "")
        auto_title = " ".join(seed.split())[:52]
        if auto_title:
            await db.update_conversation(conv_id, title=auto_title, preset=preset["id"], system_prompt=system_prompt)
    else:
        await db.update_conversation(conv_id, preset=preset["id"], system_prompt=system_prompt)

    conv["_untrusted_input"] = _has_attachments(conv) or bool(req.attachments)
    conv["_preset_name"] = harness_settings.preset_label(preset)
    att_dicts = [a.model_dump(exclude_none=True) for a in req.attachments]
    await db.add_message(conv_id, "user", req.message, attachments=att_dicts)

    llm_messages = _build_llm_messages(conv, system_prompt, req.message, req.attachments)
    tool_schemas = get_enabled_tool_schemas(req.enabled_tools)

    return StreamingResponse(
        _run_agent_turn(
            conv_id=conv_id,
            llm_messages=llm_messages,
            tool_schemas=tool_schemas,
            step_limit=step_limit,
            gen=gen,
            tool_context=_tool_context(conv, req, gen, step_limit, extra_messages=1),
        ),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )


@app.post("/api/conversations/{conv_id}/messages/{message_id}/continue")
async def api_continue(conv_id: str, message_id: str, req: GenerationParams):
    conv = await db.get_conversation(conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    messages = conv.get("messages") or []
    if not messages or messages[-1]["id"] != message_id or messages[-1]["role"] != "assistant":
        raise HTTPException(status_code=409, detail="Only the latest assistant message can be continued")
    continuation = await db.get_message_continuation(conv_id, message_id)
    if not continuation:
        raise HTTPException(status_code=409, detail="This message finished normally; nothing to continue")

    preset = await harness_settings.get_preset(req.preset)
    system_prompt = req.system_prompt if req.system_prompt is not None else conv["system_prompt"]
    gen = _resolve_generation(req, preset)

    conv["_preset_name"] = harness_settings.preset_label(preset)
    conv["_untrusted_input"] = _has_attachments(conv)
    llm_messages = _build_history_messages(conv, system_prompt, stop_at_message_id=message_id)
    tool_schemas = get_enabled_tool_schemas(req.enabled_tools)
    step_limit = int(req.max_tool_steps or preset.get("max_tool_steps") or MAX_TOOL_STEPS)

    return StreamingResponse(
        _run_agent_turn(
            conv_id=conv_id,
            llm_messages=llm_messages,
            tool_schemas=tool_schemas,
            step_limit=step_limit,
            gen=gen,
            continuation=continuation,
            existing_message_id=message_id,
            tool_context=_tool_context(conv, req, gen, step_limit),
        ),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )
