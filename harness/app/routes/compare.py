from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import activity, compare, runs
from .common import errors_as

router = APIRouter()


class CompareEntry(BaseModel):
    repo: str
    quant: str
    extra_args: str = ""


class CompareReq(BaseModel):
    entries: list[CompareEntry] = Field(min_length=1, max_length=12)
    repeats: int = Field(default=1, ge=1, le=5)


@router.get("/api/compare")
async def api_compare():
    return compare.snapshot()


@router.post("/api/compare/start")
async def api_compare_start(req: CompareReq):
    if runs.active_ids():
        raise HTTPException(status_code=409, detail="Wait for the running reply to finish first")
    if activity.compact_is_running():
        raise HTTPException(status_code=409, detail="Wait for Compact to finish first")
    with errors_as({ValueError: 400}):
        await compare.start([e.model_dump() for e in req.entries], req.repeats)
    return compare.snapshot()


@router.post("/api/compare/stop")
async def api_compare_stop():
    compare.request_stop()
    return compare.snapshot()


@router.delete("/api/compare/results/{result_id}")
async def api_compare_delete(result_id: str):
    if not compare.delete_result(result_id):
        raise HTTPException(status_code=404, detail="Result not found")
    return compare.snapshot()
