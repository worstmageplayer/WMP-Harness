import asyncio
import json
import logging
from contextlib import contextmanager
from typing import Any, AsyncGenerator, Awaitable, Iterator

from fastapi import HTTPException, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from .. import activity, compare, harness_settings
from .. import database as db
from ..config import THINKING_LEVELS

logger = logging.getLogger(__name__)

EFFORT_PATTERN = "^(" + "|".join(THINKING_LEVELS) + ")$"
HEARTBEAT_SECONDS = 5.0
KEEP_OPEN_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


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


@contextmanager
def errors_as(statuses: dict[type[Exception], int]) -> Iterator[None]:
    try:
        yield
    except tuple(statuses) as exc:
        status = next(code for kind, code in statuses.items() if isinstance(exc, kind))
        raise HTTPException(status_code=status, detail=str(exc))


def refuse_while_comparing() -> None:
    if compare.is_running():
        raise HTTPException(status_code=409, detail="Compare is running. Stop it first")


async def conv_or_404(conv_id: str) -> dict[str, Any]:
    conv = await db.get_conversation(conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conv


async def presets_list() -> list[dict[str, Any]]:
    return list((await harness_settings.all_presets()).values())


def event_stream(events: AsyncGenerator[tuple[str, dict[str, Any]], None]) -> StreamingResponse:
    async def body() -> AsyncGenerator[str, None]:
        async for name, data in events:
            yield f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

    return StreamingResponse(body(), media_type="text/event-stream", headers=KEEP_OPEN_HEADERS)


async def patient(work: Awaitable[dict[str, Any]]) -> Response:
    activity.touch()
    task = asyncio.ensure_future(work)
    try:
        await asyncio.wait({task}, timeout=HEARTBEAT_SECONDS)
    except asyncio.CancelledError:
        task.cancel()
        raise
    if task.done():
        with errors_as({RuntimeError: 503}):
            return JSONResponse(task.result())

    async def body() -> AsyncGenerator[str, None]:
        try:
            while not task.done():
                activity.touch()
                yield " "
                await asyncio.wait({task}, timeout=HEARTBEAT_SECONDS)
            try:
                out = task.result()
            except Exception as exc:
                logger.exception("A long request failed")
                out = {"failed": 503, "detail": str(exc) or type(exc).__name__}
            yield json.dumps(out, ensure_ascii=False)
        finally:
            task.cancel()

    return StreamingResponse(body(), media_type="application/json", headers=KEEP_OPEN_HEADERS)
