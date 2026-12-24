import asyncio
from typing import Any, Awaitable

from fastapi import APIRouter, Query
from pydantic import BaseModel

from .. import activity, model_library
from ..docker_control import get_models_catalog, read_env_settings
from .common import errors_as, refuse_while_comparing

router = APIRouter()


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


def _models_payload() -> dict[str, Any]:
    catalog = get_models_catalog()
    return {**catalog, "library": model_library.library_rows(catalog)}


async def _library_call(work: Awaitable[dict[str, Any]]) -> dict[str, Any]:
    with errors_as({ValueError: 400}):
        result = await work
    return {**result, "models": await asyncio.to_thread(_models_payload)}


@router.get("/api/models")
async def api_models():
    return await asyncio.to_thread(_models_payload)


@router.get("/api/models/lookup")
async def api_models_lookup(ref: str = Query(..., max_length=500)):
    with errors_as({ValueError: 400}):
        return await model_library.lookup(ref)


@router.post("/api/models/download")
async def api_models_download(req: ModelQuantReq):
    return await _library_call(model_library.start_download(req.repo, req.quant, req.extra_args))


@router.post("/api/models/pause")
async def api_models_pause(req: ModelQuantReq):
    return await _library_call(model_library.pause_download(req.repo, req.quant))


@router.post("/api/models/delete")
async def api_models_delete(req: ModelQuantReq):
    return await _library_call(model_library.delete_quant(req.repo, req.quant))


@router.post("/api/models/flags")
async def api_models_flags(req: ModelFlagsReq):
    async def _set() -> dict[str, Any]:
        return model_library.set_extra_args(req.repo, req.extra_args)

    return await _library_call(_set())


@router.post("/api/models/switch")
async def api_switch_model(req: SwitchModelReq):
    refuse_while_comparing()
    activity.touch()
    repo = (req.model_repo or "").strip() or str(read_env_settings().get("MODEL_REPO") or "")
    with errors_as({ValueError: 400}):
        result = await model_library.switch(repo, req.quant)
    activity.touch()
    result["models"] = await asyncio.to_thread(_models_payload)
    return result


@router.post("/api/models/vision")
async def api_models_vision(req: ModelVisionReq):
    refuse_while_comparing()
    return await _library_call(model_library.set_vision(req.repo, req.enabled))
