import asyncio
import logging
from typing import Any, AsyncGenerator

from fastapi import APIRouter, Query
from pydantic import BaseModel

from .. import activity, harness_settings, model_library
from ..config import get_runtime_config
from ..docker_control import (
    ensure_api_key,
    estimate_max_context,
    get_container_status,
    read_env_settings,
    restart_llama,
    start_llama,
    stop_llama,
    stream_llama_logs,
    write_env_settings,
)
from ..download_progress import get_download_progress
from .common import errors_as, event_stream, presets_list, refuse_while_comparing

logger = logging.getLogger(__name__)

router = APIRouter()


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


async def server_download(models: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = get_runtime_config()
    return await get_download_progress(
        model_repo=cfg["model_repo"],
        active_quant=cfg["model_quant"],
        models_catalog=models,
        skip_oids=await asyncio.to_thread(model_library.pending_oids, cfg["model_repo"]),
    )


@router.get("/api/docker/status")
async def api_docker_status():
    return await get_container_status()


@router.post("/api/docker/start")
async def api_docker_start():
    refuse_while_comparing()
    activity.touch()
    return await start_llama()


@router.post("/api/docker/stop")
async def api_docker_stop():
    refuse_while_comparing()
    return await stop_llama()


@router.post("/api/docker/restart")
async def api_docker_restart():
    refuse_while_comparing()
    activity.touch()
    return await restart_llama()


@router.get("/api/docker/api-key")
async def api_docker_api_key():
    with errors_as({OSError: 500}):
        return {"api_key": await asyncio.to_thread(ensure_api_key)}


async def _log_events(tail: int) -> AsyncGenerator[tuple[str, dict[str, Any]], None]:
    try:
        async for line in stream_llama_logs(tail=tail, get_progress=server_download):
            yield "log", {"line": line}
        yield "done", {"message": "Log stream ended"}
    except Exception as exc:
        logger.exception("The log stream stopped")
        yield "error", {"message": str(exc)}


@router.get("/api/docker/logs")
async def api_docker_logs(tail: int = Query(default=200, ge=1, le=2000)):
    return event_stream(_log_events(tail))


@router.get("/api/settings")
async def api_get_settings():
    return {
        "settings": read_env_settings(),
        "max_context": await estimate_max_context(),
        "harness_settings": await harness_settings.harness_snapshot(),
        "presets": await presets_list(),
    }


@router.get("/api/settings/max-context")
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


@router.post("/api/settings")
async def api_update_settings(req: UpdateSettingsReq):
    refuse_while_comparing()
    updates = req.model_dump(exclude={"apply_restart"}, exclude_none=True)
    if "MODEL_REPO" in updates or "MODEL_QUANT" in updates:
        updates["MODEL_FILE"] = ""
    if "MODEL_REPO" in updates:
        updates["MMPROJ_FILE"] = ""
    with errors_as({ValueError: 400}):
        saved = write_env_settings(updates)

    result: dict[str, Any] = {"ok": True, "settings": saved}
    if req.apply_restart:
        activity.touch()
        result["restart"] = await restart_llama()
    return result
