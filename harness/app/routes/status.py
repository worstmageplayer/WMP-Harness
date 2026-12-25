import asyncio
import logging
from typing import Any

import psutil
from fastapi import APIRouter

from .. import activity, compare, harness_settings, model_library, runs, sandbox
from ..config import TOOL_GROUPS, get_runtime_config
from ..docker_control import get_container_status, get_models_catalog, image_download, last_start_error
from ..llm_client import get_llama_status
from ..system_monitor import get_gpu_telemetry
from .common import presets_list
from .server import server_download

logger = logging.getLogger(__name__)

router = APIRouter()

SHOWN_CONFIG = (
    "model_repo",
    "model_quant",
    "model_alias",
    "ctx_size",
    "vram_fit_target_mib",
    "cpu_threads",
    "idle_stop_minutes",
    "llama_extra_args",
    "llama_port",
    "web_port",
)


async def _why_not_ready(state: str, docker: dict[str, Any]) -> dict[str, str]:
    image = image_download()
    if image["active"]:
        return {
            "state": "loading",
            "detail": "Downloading the Docker image (several GB, once).",
        }
    if docker.get("failed"):
        error = await last_start_error()
        detail = f"llama-server failed to start: {error}" if error else "llama-server failed to start. Open the logs."
        return {"state": "offline", "detail": detail}
    if docker.get("state") in ("exited", "not_created", "created"):
        error = image["error"]
        detail = f"llama-server failed to start: {error}" if error else "llama-server is stopped."
        return {"state": "offline", "detail": detail}
    if docker.get("state") == "docker_unavailable" and state == "loading":
        return {"state": "offline", "detail": "Docker isn't running."}
    return {}


async def _running_download(models: dict[str, Any]) -> dict[str, Any] | None:
    try:
        progress = await server_download(models)
    except Exception:
        logger.exception("Couldn't read the download progress")
        return None
    return progress if progress.get("active") else None


def _memory() -> dict[str, float]:
    mem = psutil.virtual_memory()
    return {
        "ram_total_gb": round(mem.total / (1024**3), 1),
        "ram_used_gb": round(mem.used / (1024**3), 1),
        "ram_percent": mem.percent,
    }


@router.get("/api/status")
async def api_status():
    cfg = get_runtime_config()
    llama, docker, gpu, models, sandbox_summary = await asyncio.gather(
        get_llama_status(),
        get_container_status(),
        get_gpu_telemetry(),
        asyncio.to_thread(get_models_catalog),
        asyncio.to_thread(sandbox.get_sandbox_summary),
    )

    download = None
    if llama.get("state") != "ready":
        reason = await _why_not_ready(llama.get("state"), docker)
        if not reason and docker.get("running"):
            download = await _running_download(models)
            if download:
                reason = {"detail": download["summary"]}
        llama.update(reason)

    return {
        "llama": llama,
        "docker": docker,
        "download": download,
        "library": model_library.library_rows(models),
        "gpu": gpu,
        "config": {key: cfg[key] for key in SHOWN_CONFIG},
        "idle_stop_minutes": cfg["idle_stop_minutes"],
        "idle_seconds": int(activity.idle_seconds()),
        "system": _memory(),
        "running_chats": runs.active_ids(),
        "comparing": compare.is_running(),
        "presets": await presets_list(),
        "harness_settings": await harness_settings.harness_snapshot(),
        "tool_groups": TOOL_GROUPS,
        "models": models,
        "sandbox": sandbox_summary,
    }
