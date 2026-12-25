import asyncio
import logging
import os
import signal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from .. import compare, runs
from ..config import PID_FILE
from ..docker_control import get_container_status, stop_llama
from ..system_monitor import ProtectedProcessError, get_processes, get_telemetry, terminate_pids
from .common import errors_as

logger = logging.getLogger(__name__)

router = APIRouter()

EXIT_DELAY = 0.25


class KillProcessReq(BaseModel):
    pids: list[int] = Field(default_factory=list)
    force: bool = False


async def _stop_llama_or_give_up() -> None:
    try:
        docker = await asyncio.wait_for(get_container_status(), timeout=3.0)
        if docker.get("running"):
            await asyncio.wait_for(stop_llama(), timeout=20.0)
    except Exception:
        logger.exception("Couldn't stop the model before closing")


def _remove_own_pid_file() -> None:
    try:
        if PID_FILE.is_file() and PID_FILE.read_text(encoding="utf-8").strip() == str(os.getpid()):
            PID_FILE.unlink(missing_ok=True)
    except OSError:
        pass


@router.post("/api/harness/shutdown")
async def api_harness_shutdown():
    await compare.stop(restart=False)
    await runs.stop_all()
    await _stop_llama_or_give_up()
    _remove_own_pid_file()
    asyncio.get_running_loop().call_later(EXIT_DELAY, os.kill, os.getpid(), signal.SIGTERM)
    return {"status": "shutting_down"}


@router.get("/api/system/telemetry")
async def api_system_telemetry():
    return await get_telemetry()


@router.get("/api/system/processes")
async def api_system_processes(
    grouped: bool = Query(default=True),
    include_system: bool = Query(default=False),
):
    return await get_processes(grouped=grouped, include_system=include_system)


@router.post("/api/system/kill")
async def api_system_kill(req: KillProcessReq):
    if not req.pids:
        raise HTTPException(status_code=400, detail="At least one PID is required.")
    try:
        with errors_as({ValueError: 400}):
            return await terminate_pids(req.pids, force=req.force)
    except ProtectedProcessError as exc:
        raise HTTPException(status_code=403, detail={"message": str(exc), "refused": exc.refused})
