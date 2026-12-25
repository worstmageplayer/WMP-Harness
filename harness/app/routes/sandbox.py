import asyncio

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .. import sandbox
from .common import errors_as

router = APIRouter()

HANDOFF_ERRORS = {
    FileNotFoundError: 404,
    sandbox.SandboxPolicyError: 403,
    sandbox.SandboxUnavailableError: 503,
    sandbox.SandboxError: 503,
    ValueError: 400,
    sandbox.SandboxError: 409,
}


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
    commit: str | None = Field(default=None, pattern="^([0-9a-f]{40}|[0-9a-f]{64})$")


@router.get("/api/sandbox/status")
async def api_sandbox_status():
    return await asyncio.to_thread(sandbox.get_sandbox_status)


@router.post("/api/sandbox/whitelist/check")
async def api_sandbox_whitelist_check(req: WhitelistCheckReq):
    with errors_as({ValueError: 400}):
        return await asyncio.to_thread(sandbox.classify_directory, req.path)


@router.post("/api/sandbox/whitelist")
async def api_sandbox_whitelist_add(req: WhitelistAddReq):
    with errors_as({ValueError: 400}):
        res = await asyncio.to_thread(sandbox.add_allowed_dir, req.path, req.confirm_risky)

    if res.get("ok"):
        return await asyncio.to_thread(sandbox.get_sandbox_status)

    status_code = int(res.pop("status_code", 400))
    res.pop("ok", None)
    reasons = res.get("reasons") or []
    msg = "; ".join(str(r) for r in reasons) or "Directory cannot be added to whitelist."
    res["message"] = msg
    res["detail"] = msg
    return JSONResponse(status_code=status_code, content=res)


@router.delete("/api/sandbox/whitelist")
async def api_sandbox_whitelist_remove(path: str = Query(...)):
    removed = await asyncio.to_thread(sandbox.remove_allowed_dir, path)
    if not removed:
        raise HTTPException(status_code=404, detail="Directory is not in the whitelist.")
    return await asyncio.to_thread(sandbox.get_sandbox_status)


@router.post("/api/sandbox/workbench/prune")
async def api_sandbox_workbench_prune(req: WorkbenchPruneReq):
    with errors_as({sandbox.SandboxPolicyError: 400, FileNotFoundError: 404}):
        removed = await asyncio.to_thread(sandbox.prune_workbenches, req.all, req.repo_name)
    status = await asyncio.to_thread(sandbox.get_sandbox_status)
    return {"removed": removed, "status": status}


@router.get("/api/sandbox/handoff/{repo_name}/diff")
async def api_sandbox_handoff_diff(repo_name: str):
    with errors_as(HANDOFF_ERRORS):
        return await asyncio.to_thread(sandbox.get_handoff_diff, repo_name)


@router.post("/api/sandbox/handoff/{repo_name}/merge")
async def api_sandbox_handoff_merge(repo_name: str, req: MergeHandoffReq):
    with errors_as(HANDOFF_ERRORS):
        res = await asyncio.to_thread(sandbox.merge_handoff, repo_name, req.confirm, req.allow_dirty, req.commit)

    status_code = int(res.pop("status_code", 200))
    if status_code != 200:
        res.setdefault("detail", res.get("message", "Merge failed"))
        return JSONResponse(status_code=status_code, content=res)
    return res
