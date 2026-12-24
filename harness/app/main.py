import asyncio
import json
import os
import signal
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncGenerator, Awaitable
from urllib.parse import quote

import psutil
from fastapi import FastAPI, File, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import database as db
from . import compare, harness_settings, history, model_library, runs, sandbox, trash
from .chat_titles import first_exchange, generate_title
from .config import MAX_TOOL_STEPS, PID_FILE, THINKING_LEVELS, get_runtime_config
from .context_compactor import (
    analyze_conversation_threads,
    assemble_summary_markdown,
    compute_context_usage,
    generate_compaction_preview,
    normalize_fidelity_level,
)
from .docker_control import (
    cancel_image_download,
    estimate_max_context,
    get_container_status,
    get_download_progress,
    get_models_catalog,
    image_download,
    last_start_error,
    read_env_settings,
    restart_llama,
    start_llama,
    stop_llama,
    stream_llama_logs,
    write_env_settings,
)
from .llm_client import get_llama_status, get_llama_usage, nearest_effort, stream_chat_completion, tokenize_texts
from .file_extract import MAX_UPLOAD_BYTES, extract_text_from_bytes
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

_last_activity_ts: float = time.monotonic()
_active_chats: int = 0
CHECKPOINT_SECONDS = 5.0
HEARTBEAT_SECONDS = 5.0
_idle_monitor_task: asyncio.Task[None] | None = None


def _touch_activity() -> None:
    global _last_activity_ts
    _last_activity_ts = time.monotonic()


_seen_usage: int | None = None


async def _stop_if_idle() -> None:
    global _seen_usage
    idle_mins = int(get_runtime_config().get("idle_stop_minutes", 0) or 0)
    if idle_mins <= 0 or _active_chats > 0 or compare.is_running():
        return
    usage = await get_llama_usage()
    if usage:
        if usage["busy"] or (_seen_usage is not None and usage["tokens"] != _seen_usage):
            _touch_activity()
        _seen_usage = usage["tokens"]
    if time.monotonic() - _last_activity_ts >= idle_mins * 60:
        docker_st = await get_container_status()
        if docker_st.get("running"):
            await stop_llama()
            _touch_activity()


async def _idle_auto_stop_loop() -> None:
    while True:
        try:
            await asyncio.sleep(30.0)
            await _stop_if_idle()
        except asyncio.CancelledError:
            break
        except Exception:
            # Never crash the background watcher on transient errors
            continue


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _idle_monitor_task
    await db.init_db()
    trash.clear()
    _touch_activity()
    _idle_monitor_task = asyncio.create_task(_idle_auto_stop_loop())
    compare.recover()
    try:
        yield
    finally:
        await runs.stop_all()
        await compare.stop()
        await cancel_image_download()
        trash.clear()
        if _idle_monitor_task is not None:
            _idle_monitor_task.cancel()
            try:
                await _idle_monitor_task
            except asyncio.CancelledError:
                pass


class PageFiles(StaticFiles):
    def file_response(self, *args: Any, **kwargs: Any) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


app = FastAPI(title="WMP Harness", lifespan=lifespan)
app.mount("/static", PageFiles(directory=str(STATIC_DIR)), name="static")


class CreateConversationReq(BaseModel):
    title: str = "New Chat"
    preset: str = "thinking"
    system_prompt: str | None = None


class UpdateConversationReq(BaseModel):
    title: str | None = None
    preset: str | None = None
    system_prompt: str | None = None


EFFORT_PATTERN = "^(" + "|".join(THINKING_LEVELS) + ")$"


class AttachmentItem(BaseModel):
    name: str
    content: str = ""
    data: str | None = Field(default=None, max_length=12_000_000, pattern=r"^data:image/(png|jpeg);base64,[A-Za-z0-9+/]+=*$")
    width: int | None = Field(default=None, ge=1, le=16384)
    height: int | None = Field(default=None, ge=1, le=16384)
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
    reasoning_effort: str | None = Field(default=None, pattern=EFFORT_PATTERN)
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
    reasoning_effort: str = Field(default="high", pattern=EFFORT_PATTERN)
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


class ModelQuantReq(BaseModel):
    repo: str
    quant: str
    extra_args: str | None = None


class ModelFlagsReq(BaseModel):
    repo: str
    extra_args: str = ""


class ModelVisionReq(BaseModel):
    repo: str
    enabled: bool


class CompareEntry(BaseModel):
    repo: str
    quant: str
    extra_args: str = ""


class CompareReq(BaseModel):
    entries: list[CompareEntry] = Field(min_length=1, max_length=12)
    repeats: int = Field(default=1, ge=1, le=5)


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


class CompactAnalyzeReq(ContextUsageReq):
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


def _refuse_while_comparing() -> None:
    if compare.is_running():
        raise HTTPException(status_code=409, detail="Compare is running. Stop it first")


async def _conv_or_404(conv_id: str) -> dict[str, Any]:
    conv = await db.get_conversation(conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conv


async def _presets_list() -> list[dict[str, Any]]:
    return list((await harness_settings.all_presets()).values())


@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


async def _server_download(models: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = get_runtime_config()
    return await get_download_progress(
        model_repo=cfg["model_repo"],
        active_quant=cfg["model_quant"],
        models_catalog=models,
        skip_oids=await asyncio.to_thread(model_library.pending_oids, cfg["model_repo"]),
    )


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
        image = image_download()
        if image["active"]:
            llama["state"] = "loading"
            llama["detail"] = "Downloading the Docker image for llama-server. It is several GB and only needed once."
        elif docker.get("failed"):
            llama["state"] = "offline"
            err = await last_start_error()
            llama["detail"] = f"llama-server failed to start: {err}" if err else "llama-server failed to start. Open the logs."
        elif d_state in ("exited", "not_created", "created"):
            llama["state"] = "offline"
            llama["detail"] = f"llama-server failed to start: {image['error']}" if image["error"] else "llama-server is stopped."
        elif d_state == "docker_unavailable" and llama.get("state") == "loading":
            llama["state"] = "offline"
            llama["detail"] = "llama-server unreachable (Docker daemon unavailable)."
        elif docker.get("running"):
            try:
                prog = await _server_download(models)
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
        "library": model_library.library_rows(models),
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
        "running_chats": runs.active_ids(),
        "comparing": compare.is_running(),
        "presets": await _presets_list(),
        "harness_settings": await harness_settings.harness_snapshot(),
        "tool_groups": TOOL_GROUPS,
        "models": models,
        "sandbox": sandbox_summary,
    }


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


_SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


@app.get("/api/docker/status")
async def api_docker_status():
    return await get_container_status()


@app.post("/api/docker/start")
async def api_docker_start():
    _refuse_while_comparing()
    _touch_activity()
    return await start_llama()


@app.post("/api/docker/stop")
async def api_docker_stop():
    _refuse_while_comparing()
    return await stop_llama()


@app.post("/api/docker/restart")
async def api_docker_restart():
    _refuse_while_comparing()
    _touch_activity()
    return await restart_llama()


@app.get("/api/docker/logs")
async def api_docker_logs(tail: int = Query(default=200, ge=1, le=2000)):
    async def log_stream() -> AsyncGenerator[str, None]:
        try:
            async for line in stream_llama_logs(tail=tail, get_progress=_server_download):
                yield _sse("log", {"line": line})
            yield _sse("done", {"message": "Log stream ended"})
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            yield _sse("error", {"message": str(exc)})

    return StreamingResponse(log_stream(), media_type="text/event-stream", headers=_SSE_HEADERS)


@app.get("/api/settings")
async def api_get_settings():
    return {
        "settings": read_env_settings(),
        "max_context": await estimate_max_context(),
        "harness_settings": await harness_settings.harness_snapshot(),
        "presets": await _presets_list(),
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
    _refuse_while_comparing()
    updates = req.model_dump(exclude={"apply_restart"}, exclude_none=True)
    if "MODEL_REPO" in updates or "MODEL_QUANT" in updates:
        updates["MODEL_FILE"] = ""
    if "MODEL_REPO" in updates:
        updates["MMPROJ_FILE"] = ""
    try:
        saved = write_env_settings(updates)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    result: dict[str, Any] = {"ok": True, "settings": saved}
    if req.apply_restart:
        _touch_activity()
        result["restart"] = await restart_llama()
    return result


def _models_payload() -> dict[str, Any]:
    catalog = get_models_catalog()
    return {**catalog, "library": model_library.library_rows(catalog)}


async def _library_call(coro: Any) -> dict[str, Any]:
    try:
        result = await coro
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {**result, "models": await asyncio.to_thread(_models_payload)}


@app.get("/api/models")
async def api_models():
    return await asyncio.to_thread(_models_payload)


@app.get("/api/models/lookup")
async def api_models_lookup(ref: str = Query(..., max_length=500)):
    try:
        return await model_library.lookup(ref)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/models/download")
async def api_models_download(req: ModelQuantReq):
    return await _library_call(model_library.start_download(req.repo, req.quant, req.extra_args))


@app.post("/api/models/pause")
async def api_models_pause(req: ModelQuantReq):
    return await _library_call(model_library.pause_download(req.repo, req.quant))


@app.post("/api/models/delete")
async def api_models_delete(req: ModelQuantReq):
    return await _library_call(model_library.delete_quant(req.repo, req.quant))


@app.post("/api/models/flags")
async def api_models_flags(req: ModelFlagsReq):
    async def _set() -> dict[str, Any]:
        return model_library.set_extra_args(req.repo, req.extra_args)

    return await _library_call(_set())


@app.post("/api/models/switch")
async def api_switch_model(req: SwitchModelReq):
    _refuse_while_comparing()
    _touch_activity()
    repo = (req.model_repo or "").strip() or str(read_env_settings().get("MODEL_REPO") or "")
    try:
        result = await model_library.switch(repo, req.quant)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    _touch_activity()
    result["models"] = await asyncio.to_thread(_models_payload)
    return result


@app.post("/api/models/vision")
async def api_models_vision(req: ModelVisionReq):
    _refuse_while_comparing()
    return await _library_call(model_library.set_vision(req.repo, req.enabled))


@app.get("/api/compare")
async def api_compare():
    return compare.snapshot()


@app.post("/api/compare/start")
async def api_compare_start(req: CompareReq):
    if runs.active_ids():
        raise HTTPException(status_code=409, detail="Wait for the running reply to finish first")
    try:
        await compare.start([e.model_dump() for e in req.entries], req.repeats)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return compare.snapshot()


@app.post("/api/compare/stop")
async def api_compare_stop():
    compare.request_stop()
    return compare.snapshot()


@app.delete("/api/compare/results/{result_id}")
async def api_compare_delete(result_id: str):
    if not compare.delete_result(result_id):
        raise HTTPException(status_code=404, detail="Result not found")
    return compare.snapshot()


@app.post("/api/harness/shutdown")
async def api_harness_shutdown():
    await compare.stop(restart=False)
    await runs.stop_all()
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
    conv = await _conv_or_404(conv_id)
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
    run = runs.get(conv_id)
    conv["running"] = run is not None and run.message_id is not None
    if conv["running"]:
        conv["messages"] = [
            {**(run.base or {**m, "content": "", "thinking": "", "tool_events": [], "metrics": {}}), "truncated": False}
            if m["id"] == run.message_id
            else m
            for m in conv.get("messages") or []
        ]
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
    await _conv_or_404(conv_id)
    snap = req.model_dump()
    snap["preset"] = (await harness_settings.get_preset(req.preset))["id"]
    known = {g["id"] for g in TOOL_GROUPS}
    snap["enabled_tools"] = [t for t in dict.fromkeys(req.enabled_tools) if t in known]
    await harness_settings.save_chat_snapshot(conv_id, snap)
    return {"ok": True}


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
    out["presets"] = await _presets_list()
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
        raise HTTPException(status_code=409, detail=str(exc))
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
    change = await harness_settings.delete_preset(preset_id)
    if not change:
        raise HTTPException(status_code=404, detail="Custom preset not found")
    return {"presets": await _presets_list(), "change_id": change["id"]}


@app.post("/api/conversations/{conv_id}/auto-title")
async def api_auto_title(conv_id: str):
    conv = await _conv_or_404(conv_id)
    result = {"title": conv["title"], "title_state": conv.get("title_state"), "generated": False}
    if not await db.get_app_setting("auto_titles", True):
        return result
    if conv.get("title_state") != "pending" or conv_id in _titles_in_flight or _active_chats > 0 or compare.is_running():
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
    await runs.stop(conv_id)
    rows = await db.delete_conversation(conv_id)
    if not rows:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {"deleted": True, "undo": trash.keep(lambda: db.restore_conversation(rows))}


@app.post("/api/undo/{token}")
async def api_undo_delete(token: str):
    try:
        await trash.undo(token)
    except trash.UndoError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=500, detail=f"Couldn't undo: {exc}")
    return {"ok": True}


@app.get("/api/conversations/{conv_id}/export")
async def api_export_conversation(conv_id: str):
    conv = await _conv_or_404(conv_id)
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


async def _usage(
    conv: dict[str, Any],
    req: Any,
    draft_text: str = "",
    draft_attachments: list[AttachmentItem] | None = None,
) -> dict[str, Any]:
    return await compute_context_usage(
        conv,
        system_prompt=req.system_prompt,
        tool_schemas=get_enabled_tool_schemas(req.enabled_tools),
        draft_text=draft_text,
        draft_attachments=[a.model_dump() for a in draft_attachments or []],
    )


@app.post("/api/conversations/{conv_id}/context")
async def api_conversation_context(conv_id: str, req: ContextUsageReq | None = None):
    conv = await _conv_or_404(conv_id)

    req = req or ContextUsageReq()
    return await _usage(conv, req, req.draft_text, req.draft_attachments)


async def _patient(work: Awaitable[dict[str, Any]]) -> Response:
    _touch_activity()
    task = asyncio.ensure_future(work)
    try:
        await asyncio.wait({task}, timeout=HEARTBEAT_SECONDS)
    except asyncio.CancelledError:
        task.cancel()
        raise
    if task.done():
        try:
            return JSONResponse(task.result())
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc))

    async def body() -> AsyncGenerator[str, None]:
        try:
            while not task.done():
                _touch_activity()
                yield " "
                await asyncio.wait({task}, timeout=HEARTBEAT_SECONDS)
            try:
                out = task.result()
            except Exception as exc:
                out = {"failed": 503, "detail": str(exc) or type(exc).__name__}
            yield json.dumps(out, ensure_ascii=False)
        finally:
            task.cancel()

    return StreamingResponse(body(), media_type="application/json", headers=_SSE_HEADERS)


@app.post("/api/conversations/{conv_id}/compact/analyze")
async def api_compact_analyze(conv_id: str, req: CompactAnalyzeReq | None = None):
    _refuse_while_comparing()
    conv = await _conv_or_404(conv_id)

    req = req or CompactAnalyzeReq()

    async def work() -> dict[str, Any]:
        usage = await _usage(conv, req, req.draft_text, req.draft_attachments)
        analysis = await analyze_conversation_threads(
            usage,
            custom_instructions=req.custom_instructions,
            conv=conv,
        )
        return {**analysis, "context": usage}

    return await _patient(work())


@app.post("/api/conversations/{conv_id}/compact/preview")
async def api_compact_preview(conv_id: str, req: CompactPreviewReq):
    _refuse_while_comparing()
    conv = await _conv_or_404(conv_id)

    async def work() -> dict[str, Any]:
        usage = await _usage(conv, req)
        preview = await generate_compaction_preview(
            usage,
            [t.model_dump() for t in req.threads],
            answers=req.answers,
            questions=req.questions,
            custom_instructions=req.custom_instructions,
            conv=conv,
        )
        return {**preview, "context": usage}

    return await _patient(work())


@app.post("/api/conversations/{conv_id}/compact/apply")
async def api_compact_apply(conv_id: str, req: CompactApplyReq | None = None):
    conv = await _conv_or_404(conv_id)
    if runs.get(conv_id):
        raise HTTPException(status_code=409, detail="Wait for the reply to finish first")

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
        pre_usage = await _usage(conv, req)
        tokens_before = sum(int(t.get("tokens") or 0) for t in pre_usage.get("active_turns") or [])

    mem_sys_text = history.format_compacted_memory_system_text(summary_markdown)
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
    usage = await _usage(updated_conv, req)
    return {
        "ok": True,
        "compaction": compaction,
        "conversation": updated_conv,
        "context": usage,
        "exact": exact,
    }


@app.post("/api/conversations/{conv_id}/compact/undo")
async def api_compact_undo(conv_id: str, req: ContextUsageReq | None = None):
    await _conv_or_404(conv_id)

    req = req or ContextUsageReq()
    restored = await db.undo_active_compaction(conv_id)
    updated_conv = await db.get_conversation(conv_id)
    usage = await _usage(updated_conv, req, req.draft_text, req.draft_attachments)
    return {
        "ok": True,
        "active_compaction": restored,
        "conversation": updated_conv,
        "context": usage,
    }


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


_HANDOFF_ERRORS = (FileNotFoundError, sandbox.SandboxPolicyError, sandbox.SandboxUnavailableError, ValueError)


def _handoff_error(exc: Exception) -> HTTPException:
    if isinstance(exc, FileNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, sandbox.SandboxPolicyError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, sandbox.SandboxUnavailableError):
        return HTTPException(status_code=503, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


@app.get("/api/sandbox/handoff/{repo_name}/diff")
async def api_sandbox_handoff_diff(repo_name: str):
    try:
        return await asyncio.to_thread(sandbox.get_handoff_diff, repo_name)
    except _HANDOFF_ERRORS as exc:
        raise _handoff_error(exc)


@app.post("/api/sandbox/handoff/{repo_name}/merge")
async def api_sandbox_handoff_merge(repo_name: str, req: MergeHandoffReq):
    try:
        res = await asyncio.to_thread(
            sandbox.merge_handoff,
            repo_name,
            req.confirm,
            req.allow_dirty,
        )
    except _HANDOFF_ERRORS as exc:
        raise _handoff_error(exc)

    status_code = int(res.pop("status_code", 200))
    if status_code != 200:
        res.setdefault("detail", res.get("message", "Merge failed"))
        return JSONResponse(status_code=status_code, content=res)
    return res


@app.get("/api/workspace/files")
async def api_workspace_files():
    return {"files": list_workspace_files()}


async def _read_upload(file: UploadFile) -> bytes:
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        limit_mb = MAX_UPLOAD_BYTES // (1024 * 1024)
        raise HTTPException(status_code=413, detail=f"File exceeds {limit_mb} MB upload limit")
    return data


def _workspace_file_or_404(file_path: str) -> Path:
    try:
        target = safe_workspace_path(file_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return target


@app.post("/api/attachments/extract")
async def api_extract_attachment(file: UploadFile = File(...)):
    data = await _read_upload(file)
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
    data = await _read_upload(file)
    target.write_bytes(data)
    return {"path": name, "size": len(data)}


@app.get("/api/workspace/files/{file_path:path}")
async def api_workspace_download(file_path: str):
    target = _workspace_file_or_404(file_path)
    return FileResponse(target, filename=target.name)


@app.delete("/api/workspace/files/{file_path:path}")
async def api_workspace_delete(file_path: str):
    target = _workspace_file_or_404(file_path)
    try:
        token = await trash.delete_file(target, lambda: safe_workspace_path(file_path))
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Couldn't delete: {exc}")
    return {"deleted": True, "undo": token}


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
        "reasoning_effort": pick("reasoning_effort"),
    }


async def _turn_setup(conv: dict[str, Any], req: GenerationParams) -> tuple[dict[str, Any], str, dict[str, Any], int]:
    preset = await harness_settings.get_preset(req.preset)
    system_prompt = req.system_prompt if req.system_prompt is not None else conv["system_prompt"]
    gen = _resolve_generation(req, preset)
    step_limit = int(req.max_tool_steps or preset.get("max_tool_steps") or MAX_TOOL_STEPS)
    conv["_preset_name"] = harness_settings.preset_label(preset)
    return preset, system_prompt, gen, step_limit


def _has_attachments(conv: dict[str, Any]) -> bool:
    return any(m.get("attachments") for m in conv.get("messages") or [])


def _tool_context(
    conv: dict[str, Any],
    req: GenerationParams,
    gen: dict[str, Any],
    step_limit: int,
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
        "message_count": len(conv.get("messages") or []),
    }


TOOL_CALL_CUT_OFF = (
    "Error: this tool call was cut off before its arguments were complete, because the reply ran out of room "
    "(the context window filled up, or the Max output limit was reached). Nothing was run and nothing was written. "
    "Split the work into smaller calls, for example several smaller files."
)
TOOL_CALL_STOPPED = "Error: the reply was stopped before this tool finished, so its result is unknown."
TOOL_ARGS_INVALID = "Error: the arguments for this call were not valid JSON, so nothing was run."


def _parse_args(call: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    raw = (call.get("function") or {}).get("arguments")
    try:
        parsed = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        return {"raw": raw}, True
    return (parsed if isinstance(parsed, dict) else {"raw": parsed}), False


def _step_record(thinking: str, thinking_sec: float, note: str = "") -> dict[str, Any]:
    return {"thinking": thinking.strip(), "thinking_sec": round(thinking_sec, 1), "note": note, "tools": []}


def _step_has_content(st: dict[str, Any]) -> bool:
    return bool(st.get("thinking") or st.get("note") or st.get("tools"))


async def _run_agent_turn(
    *,
    run: runs.Run,
    llm_messages: list[dict[str, Any]],
    tool_schemas: list[dict[str, Any]],
    step_limit: int,
    gen: dict[str, Any],
    n_ctx: int = 0,
    image_token_count: int = 0,
    continuation: dict[str, Any] | None = None,
    tool_context: dict[str, Any],
) -> AsyncGenerator[runs.Event, None]:
    global _active_chats
    _active_chats += 1
    _touch_activity()

    conv_id = run.conv_id
    continuation = continuation or {}
    turn_messages: list[dict[str, Any]] = list(continuation.get("turn_messages") or [])
    thinking_parts: list[str] = list(continuation.get("thinking_parts") or [])
    content_parts: list[str] = list(continuation.get("content_parts") or [])
    recorded_tool_events: list[dict[str, Any]] = list(continuation.get("tool_events") or [])
    prefill: dict[str, Any] | None = continuation.get("partial")
    start_step = int(continuation.get("step") or 0)
    thinking_sec = float(continuation.get("thinking_sec") or 0.0)
    steps: list[dict[str, Any]] = list(continuation.get("steps") or [])
    totals = {"tokens": 0, "gen_sec": 0.0, "wall_sec": 0.0, **(continuation.get("run") or {})}
    wall_before = totals["wall_sec"]
    run_started = time.monotonic()
    if continuation.get("untrusted_input"):
        tool_context["untrusted_input"] = True
    enable_thinking = gen["enable_thinking"]
    trimmed = history.trimmed_keys(conv_id)
    last_metrics: dict[str, Any] = {"model": get_runtime_config()["model_alias"]}

    async def save(
        reason: str | None,
        next_step: int = 0,
        partial: dict[str, Any] | None = None,
        error: str = "",
    ) -> dict[str, Any]:
        totals["wall_sec"] = wall_before + time.monotonic() - run_started
        now_sec, now_tokens, now_gen = unsaved_stats()
        run_stats = {**totals, "tokens": totals["tokens"] + now_tokens, "gen_sec": totals["gen_sec"] + now_gen}
        think_total = thinking_sec + now_sec
        shown_thinking, shown_content, shown_steps = list(thinking_parts), list(content_parts), list(steps)
        if partial:
            if partial["thinking"].strip():
                shown_thinking.append(partial["thinking"].strip())
            if partial["content"].strip():
                shown_content.append(partial["content"].strip())
            shown_steps.append(_step_record(partial["thinking"], partial["thinking_sec"]))
        resume = None
        if reason:
            resume = {
                "reason": reason,
                "turn_messages": turn_messages,
                "thinking_parts": thinking_parts,
                "content_parts": content_parts,
                "tool_events": recorded_tool_events,
                "partial": partial,
                "step": next_step,
                "thinking_sec": think_total,
                "untrusted_input": bool(tool_context.get("untrusted_input")),
                "steps": steps,
                "run": run_stats,
            }
        metrics = {**last_metrics, "truncated": bool(reason)}
        if think_total:
            metrics["thinking_sec"] = round(think_total, 1)
        if reason:
            metrics["stop_reason"] = reason
        if error:
            metrics["error"] = error
        metrics["run"] = {
            "tokens": run_stats["tokens"],
            "gen_sec": round(run_stats["gen_sec"], 2),
            "wall_sec": round(run_stats["wall_sec"], 1),
        }
        metrics["steps"] = [st for st in shown_steps if _step_has_content(st)]
        fields = {
            "content": "\n\n".join(shown_content).strip(),
            "thinking": "\n\n---\n\n".join(shown_thinking).strip(),
            "tool_events": recorded_tool_events,
            "metrics": metrics,
            "continuation": resume,
        }
        if run.message_id:
            await db.update_message(conv_id, run.message_id, **fields)
        else:
            run.message_id = (await db.add_message(conv_id, "assistant", **fields))["id"]
        return {k: v for k, v in metrics.items() if k != "steps"}

    step = start_step
    streaming = False
    raw_thinking = raw_content = ""
    think_start: float | None = None
    think_end = 0.0
    gen_start = 0.0
    pieces = 0
    pending_calls: list[dict[str, Any]] = []
    step_record: dict[str, Any] = {}

    def add_tool_result(call: dict[str, Any], args: dict[str, Any], result: str, note: str) -> dict[str, Any]:
        record = {"id": call["id"], "name": call["function"]["name"], "arguments": args, "result": result}
        if note:
            record["note"] = note
        recorded_tool_events.append(record)
        step_record["tools"].append(call["id"])
        turn_messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
        return record

    def unsaved_stats() -> tuple[float, int, float]:
        if not streaming:
            return 0.0, 0, 0.0
        thought = think_end - think_start if think_start is not None else 0.0
        return thought, pieces, time.monotonic() - gen_start if pieces else 0.0

    def partial_now() -> dict[str, Any] | None:
        if not streaming:
            return prefill
        before = prefill or {}
        spent = unsaved_stats()[0]
        merged = {
            "thinking": (before.get("thinking") or "") + raw_thinking,
            "content": (before.get("content") or "") + raw_content,
            "thinking_sec": float(before.get("thinking_sec") or 0.0) + spent,
        }
        return merged if merged["thinking"].strip() or merged["content"].strip() else None

    async def interrupted(reason: str, error: str = "") -> dict[str, Any]:
        next_step = step
        if pending_calls:
            for call in list(pending_calls):
                add_tool_result(call, _parse_args(call)[0], TOOL_CALL_STOPPED, "")
            pending_calls.clear()
            steps.append(step_record)
            next_step = 0
            return await save(reason, next_step, None, error)
        return await save(reason, next_step, partial_now(), error)

    try:
        await save("interrupted", start_step, prefill)
        end_step = max(start_step + 1, step_limit)
        reason: str | None = None
        while True:
            yield (
                "status",
                {
                    "text": "Thinking..." if enable_thinking else "Generating...",
                    "step": step + 1,
                    "limit": end_step,
                },
            )

            request_messages = await history.fit_to_context(
                llm_messages + turn_messages, tool_schemas, n_ctx, trimmed, image_token_count
            )
            if prefill:
                request_messages = request_messages + [_prefill_message(prefill)]

            raw_thinking = raw_content = ""
            finish_reason: str | None = None
            step_tool_calls: list[dict[str, Any]] = []
            think_start = None
            think_end = gen_start = 0.0
            pieces = 0
            streaming = True
            saved_at = time.monotonic()

            async for ev in stream_chat_completion(
                request_messages,
                tools=tool_schemas or None,
                continue_final_message=bool(prefill),
                **gen,
            ):
                _touch_activity()
                etype = ev["type"]
                if etype in ("thinking_delta", "content_delta", "tool_call_delta"):
                    pieces += 1
                    gen_start = gen_start or time.monotonic()
                if etype == "thinking_delta":
                    think_end = time.monotonic()
                    if think_start is None:
                        think_start = think_end
                    raw_thinking += ev["text"]
                    yield ("thinking_delta", {"text": ev["text"]})
                elif etype == "content_delta":
                    raw_content += ev["text"]
                    yield ("content_delta", {"text": ev["text"]})
                elif etype == "tool_call_delta":
                    yield ("tool_call_delta", {"name": ev["name"]})
                elif etype == "prompt_progress":
                    yield ("prompt_progress", {k: ev[k] for k in ("processed", "total", "cache")})
                elif etype == "completion_end":
                    raw_thinking = ev.get("raw_thinking", ev["thinking"])
                    raw_content = ev.get("raw_content", ev["content"])
                    finish_reason = ev.get("finish_reason")
                    step_tool_calls = ev["tool_calls"]
                    last_metrics = {**last_metrics, **ev["metrics"]}
                if etype != "completion_end" and time.monotonic() - saved_at >= CHECKPOINT_SECONDS:
                    await save("interrupted", step, partial_now())
                    saved_at = time.monotonic()
            streaming = False
            totals["tokens"] += int(last_metrics.get("completion_tokens") or 0)
            totals["gen_sec"] += float(last_metrics.get("gen_sec") or 0.0)

            step_think_sec = float((prefill or {}).get("thinking_sec") or 0.0)
            if think_start is not None:
                thinking_sec += think_end - think_start
                step_think_sec += think_end - think_start
            if prefill:
                raw_thinking = (prefill.get("thinking") or "") + raw_thinking
                raw_content = (prefill.get("content") or "") + raw_content
            prefill = None

            cut_off = finish_reason == "length" and bool(step_tool_calls)
            if finish_reason == "length" and not cut_off:
                prefill = {"thinking": raw_thinking, "content": raw_content, "thinking_sec": step_think_sec}
                reason = "length"
                break

            if raw_thinking.strip():
                thinking_parts.append(raw_thinking.strip())
            if not step_tool_calls:
                if raw_content.strip():
                    content_parts.append(raw_content.strip())
                steps.append(_step_record(raw_thinking, step_think_sec))
                break

            step_note = raw_content.strip()
            step_record = _step_record(raw_thinking, step_think_sec, step_note)
            sent_calls = []
            parsed: dict[int, tuple[dict[str, Any], bool]] = {}
            for idx, tc in enumerate(step_tool_calls):
                fn = tc.get("function") or {}
                args, invalid = ({}, False) if cut_off else _parse_args(tc)
                parsed[idx] = (args, invalid)
                raw_args = fn.get("arguments") or "{}"
                if cut_off or invalid:
                    raw_args = json.dumps(args, ensure_ascii=False)
                sent_calls.append({**tc, "function": {"name": fn.get("name", ""), "arguments": raw_args}})
            assistant_message: dict[str, Any] = {
                "role": "assistant",
                "content": step_note or None,
                "tool_calls": sent_calls,
            }
            if raw_thinking.strip():
                assistant_message["reasoning_content"] = raw_thinking.strip()
            turn_messages.append(assistant_message)
            pending_calls.extend(sent_calls)

            for idx, call in enumerate(sent_calls):
                tool_name = call["function"]["name"]
                args, invalid = parsed[idx]
                note = step_note if idx == 0 else ""
                yield ("status", {"text": f"Running tool: {tool_name}...", "step": step + 1})
                yield ("tool_call", {"id": call["id"], "name": tool_name, "arguments": args, "note": note})

                if cut_off:
                    result_text = TOOL_CALL_CUT_OFF
                elif invalid:
                    result_text = TOOL_ARGS_INVALID
                else:
                    result_text = await execute_tool(tool_name, args, tool_context)
                    if harness_settings.taints(tool_name):
                        tool_context["untrusted_input"] = True
                pending_calls.pop(0)
                record = add_tool_result(call, args, result_text, note)
                for event in tool_context.pop("events", []):
                    yield event
                yield ("tool_result", record)

            steps.append(step_record)
            step += 1
            if cut_off:
                reason = "length"
                break
            if step >= end_step:
                reason, step = "max_tool_steps", 0
                break
            await save("interrupted", step)

        live_metrics = await save(reason, step, prefill if reason else None)
        yield ("metrics", live_metrics)
        yield (
            "done",
            {
                "message_id": run.message_id,
                "metrics": live_metrics,
                "truncated": reason is not None,
                "stop_reason": reason,
            },
        )
    except (Exception, asyncio.CancelledError) as exc:
        stopped = isinstance(exc, asyncio.CancelledError)
        error = "" if stopped else str(exc) or type(exc).__name__
        reason = "stopped" if stopped else "error"
        live_metrics = await interrupted(reason, error)
        if error:
            yield ("error", {"message": error})
        yield ("metrics", live_metrics)
        yield (
            "done",
            {"message_id": run.message_id, "metrics": live_metrics, "truncated": True, "stop_reason": reason},
        )
    finally:
        _active_chats = max(0, _active_chats - 1)
        _touch_activity()


def _follow(run: runs.Run) -> StreamingResponse:
    async def _stream() -> AsyncGenerator[str, None]:
        async for name, data in run.follow():
            yield _sse(name, data)

    return StreamingResponse(_stream(), media_type="text/event-stream", headers=_SSE_HEADERS)


def _claim_run(conv_id: str) -> runs.Run:
    _refuse_while_comparing()
    try:
        return runs.claim(conv_id)
    except runs.RunBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


async def _start_turn(
    run: runs.Run,
    conv: dict[str, Any],
    req: GenerationParams,
    gen: dict[str, Any],
    step_limit: int,
    system_prompt: str,
    continuation: dict[str, Any] | None = None,
    stop_at_message_id: str | None = None,
) -> StreamingResponse:
    llama = await get_llama_status()
    vision = bool(llama.get("vision")) or llama.get("state") != "ready"
    llm_messages = history.build_history(conv, system_prompt, stop_at_message_id, vision)
    covered = set((conv.get("active_compaction") or {}).get("covered_message_ids") or [])
    images = [
        a
        for m in conv.get("messages") or []
        if m["id"] not in covered
        for a in m.get("attachments") or []
        if history.is_image(a)
    ]
    effort = nearest_effort(gen.pop("reasoning_effort", None), llama.get("thinking_levels") or [])
    if effort and gen["enable_thinking"]:
        gen["reasoning_effort"] = effort
    runs.start(
        run,
        _run_agent_turn(
            run=run,
            llm_messages=llm_messages,
            tool_schemas=get_enabled_tool_schemas(req.enabled_tools),
            step_limit=step_limit,
            gen=gen,
            n_ctx=int(llama.get("n_ctx") or get_runtime_config()["ctx_size"]),
            image_token_count=sum(history.image_tokens(a) for a in images) if vision else 0,
            continuation=continuation,
            tool_context=_tool_context(conv, req, gen, step_limit),
        ),
    )
    return _follow(run)


@app.post("/api/conversations/{conv_id}/chat")
async def api_chat(conv_id: str, req: ChatRequest):
    await _conv_or_404(conv_id)
    if not req.message.strip() and not req.attachments:
        raise HTTPException(status_code=400, detail="Message or attachment is required")

    run = _claim_run(conv_id)
    try:
        conv = await _conv_or_404(conv_id)
        preset, system_prompt, gen, step_limit = await _turn_setup(conv, req)
        await harness_settings.save_chat_snapshot(
            conv_id,
            {
                **gen,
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

        att_dicts = [a.model_dump(exclude_none=True) for a in req.attachments]
        user_message = await db.add_message(conv_id, "user", req.message, attachments=att_dicts)
        conv["messages"] = [*(conv.get("messages") or []), user_message]
        conv["_untrusted_input"] = _has_attachments(conv)
        return await _start_turn(run, conv, req, gen, step_limit, system_prompt)
    except BaseException:
        if run.task is None:
            run.finish()
        raise


@app.post("/api/conversations/{conv_id}/messages/{message_id}/continue")
async def api_continue(conv_id: str, message_id: str, req: GenerationParams):
    await _conv_or_404(conv_id)
    run = _claim_run(conv_id)
    try:
        conv = await _conv_or_404(conv_id)
        messages = conv.get("messages") or []
        if not messages or messages[-1]["id"] != message_id or messages[-1]["role"] != "assistant":
            raise HTTPException(status_code=409, detail="Only the latest assistant message can be continued")
        continuation = await db.get_message_continuation(conv_id, message_id)
        if not continuation:
            raise HTTPException(status_code=409, detail="This message finished normally; nothing to continue")

        _, system_prompt, gen, step_limit = await _turn_setup(conv, req)
        conv["_untrusted_input"] = _has_attachments(conv)
        run.message_id = message_id
        run.base = messages[-1]
        return await _start_turn(run, conv, req, gen, step_limit, system_prompt, continuation, message_id)
    except BaseException:
        if run.task is None:
            run.finish()
        raise


@app.get("/api/conversations/{conv_id}/stream")
async def api_follow_reply(conv_id: str):
    run = runs.get(conv_id)
    if run is None:
        raise HTTPException(status_code=404, detail="No reply is running in this chat")
    return _follow(run)


@app.post("/api/conversations/{conv_id}/stop")
async def api_stop_reply(conv_id: str):
    return {"stopped": await runs.stop(conv_id)}
