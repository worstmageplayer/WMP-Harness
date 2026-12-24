import asyncio
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

from .config import DATA_DIR

KEEP_SECONDS = 120.0
TRASH_DIR = DATA_DIR / "undo"


class UndoError(RuntimeError):
    pass


@dataclass
class _Item:
    restore: Callable[[], Awaitable[None]]
    discard: Callable[[], None]
    timer: asyncio.TimerHandle


_items: dict[str, _Item] = {}


def keep(restore: Callable[[], Awaitable[None]], discard: Callable[[], None] = lambda: None) -> str:
    token = uuid.uuid4().hex
    timer = asyncio.get_running_loop().call_later(KEEP_SECONDS, _expire, token)
    _items[token] = _Item(restore, discard, timer)
    return token


def _expire(token: str) -> None:
    item = _items.pop(token, None)
    if item:
        item.timer.cancel()
        item.discard()


async def undo(token: str) -> None:
    item = _items.pop(token, None)
    if item is None:
        raise UndoError("Too late to undo")
    try:
        await item.restore()
    except BaseException:
        if item.timer.when() > asyncio.get_running_loop().time():
            _items[token] = item
        else:
            item.discard()
        raise
    item.timer.cancel()


def clear() -> None:
    for token in list(_items):
        _expire(token)
    shutil.rmtree(TRASH_DIR, ignore_errors=True)


async def delete_file(path: Path, resolve: Callable[[], Path]) -> str:
    held = TRASH_DIR / uuid.uuid4().hex
    TRASH_DIR.mkdir(parents=True, exist_ok=True)
    await asyncio.to_thread(shutil.move, path, held)

    def put_back() -> None:
        target = resolve()
        if target.exists():
            raise UndoError(f"{target.name} exists again, so the deleted one can't come back")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(held, target)

    async def restore() -> None:
        await asyncio.to_thread(put_back)

    return keep(restore, lambda: held.unlink(missing_ok=True))
