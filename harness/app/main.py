import asyncio
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import activity, compare, runs, trash
from . import database as db
from .config import ENV_FILE
from .docker_control import cancel_image_download, ensure_api_key
from .page_guard import PageGuard
from .routes import ROUTERS

STATIC_DIR = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    with suppress(OSError):
        ensure_api_key()
    if ENV_FILE.is_file():
        db.make_private(ENV_FILE, 0o600)
    await db.init_db()
    trash.clear()
    activity.touch()
    idle_watch = asyncio.create_task(activity.watch())
    compare.recover()
    try:
        yield
    finally:
        await runs.stop_all()
        await compare.stop()
        await cancel_image_download()
        trash.clear()
        idle_watch.cancel()
        await asyncio.gather(idle_watch, return_exceptions=True)


class PageFiles(StaticFiles):
    def file_response(self, *args: Any, **kwargs: Any) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


app = FastAPI(title="WMP Harness", lifespan=lifespan, docs_url=None, redoc_url=None)
app.add_middleware(PageGuard)
app.mount("/static", PageFiles(directory=str(STATIC_DIR)), name="static")
for router in ROUTERS:
    app.include_router(router)


@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})
