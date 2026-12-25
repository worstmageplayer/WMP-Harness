import asyncio
import logging
import time
from contextlib import contextmanager
from typing import Iterator

from . import compare
from .config import get_runtime_config
from .docker_control import get_container_status, stop_llama
from .llm_client import get_llama_status, get_llama_usage

logger = logging.getLogger(__name__)

CHECK_SECONDS = 30.0

_last_used = time.monotonic()
_running_chats = 0
_seen_tokens: int | None = None
_compacts = 0


def touch() -> None:
    global _last_used
    _last_used = time.monotonic()


def idle_seconds() -> float:
    return max(0.0, time.monotonic() - _last_used)


def chat_is_running() -> bool:
    return _running_chats > 0


@contextmanager
def running_chat() -> Iterator[None]:
    global _running_chats
    _running_chats += 1
    touch()
    try:
        yield
    finally:
        _running_chats -= 1
        touch()


def compact_is_running() -> bool:
    return _compacts > 0


@contextmanager
def running_compact() -> Iterator[None]:
    global _compacts
    _compacts += 1
    try:
        yield
    finally:
        _compacts -= 1


async def stop_if_idle() -> None:
    global _seen_tokens
    idle_minutes = int(get_runtime_config().get("idle_stop_minutes", 0) or 0)
    if idle_minutes <= 0 or chat_is_running() or compare.is_running():
        return
    usage = await get_llama_usage()
    if usage:
        if usage["busy"] or (_seen_tokens is not None and usage["tokens"] != _seen_tokens):
            touch()
        _seen_tokens = usage["tokens"]
    if idle_seconds() < idle_minutes * 60:
        return
    if not (await get_container_status()).get("running"):
        return
    if (await get_llama_status())["state"] == "ready":
        await stop_llama()
    touch()


async def watch() -> None:
    while True:
        await asyncio.sleep(CHECK_SECONDS)
        try:
            await stop_if_idle()
        except Exception:
            logger.exception("Couldn't check if the model is idle")
