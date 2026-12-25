import asyncio
import logging
from typing import Any, AsyncGenerator

logger = logging.getLogger(__name__)

Event = tuple[str, dict[str, Any]]

_MERGED = {"thinking_delta", "content_delta", "tool_call_delta"}


class RunBusyError(RuntimeError):
    pass


def merge_events(events: list[Event]) -> list[Event]:
    out: list[Event] = []
    for name, data in events:
        prev = out[-1] if out else None
        if prev and prev[0] == name and name == "prompt_progress":
            out[-1] = (name, data)
        elif prev and prev[0] == name and name in _MERGED and prev[1].get("name") == data.get("name"):
            merged = {**prev[1], "count": prev[1]["count"] + 1}
            if "text" in data:
                merged["text"] = prev[1]["text"] + data["text"]
            out[-1] = (name, merged)
        elif name in _MERGED:
            out.append((name, {**data, "count": 1}))
        else:
            out.append((name, data))
    return out


class Run:
    def __init__(self, conv_id: str) -> None:
        self.conv_id = conv_id
        self.message_id: str | None = None
        self.base: dict[str, Any] = {}
        self.events: list[Event] = []
        self.finished = False
        self.stopping = False
        self.task: asyncio.Task[None] | None = None
        self.answers: dict[str, asyncio.Future[str]] = {}
        self._changed = asyncio.Event()

    async def ask(self, question_id: str, timeout: float) -> str:
        answer = self.answers[question_id] = asyncio.get_running_loop().create_future()
        try:
            return await asyncio.wait_for(answer, timeout)
        except asyncio.TimeoutError:
            return ""
        finally:
            del self.answers[question_id]

    def answer(self, question_id: str, answer: str) -> bool:
        waiting = self.answers.get(question_id)
        if waiting is None or waiting.done():
            return False
        waiting.set_result(answer)
        return True

    def _wake(self) -> None:
        changed, self._changed = self._changed, asyncio.Event()
        changed.set()

    def publish(self, event: Event) -> None:
        self.events.append(event)
        self._wake()

    def finish(self) -> None:
        if self.finished:
            return
        self.finished = True
        if _runs.get(self.conv_id) is self:
            del _runs[self.conv_id]
        self._wake()

    async def follow(self) -> AsyncGenerator[Event, None]:
        seen = len(self.events)
        for event in merge_events(self.events[:seen]):
            yield event
        while True:
            while seen < len(self.events):
                seen += 1
                yield self.events[seen - 1]
            if self.finished:
                return
            await self._changed.wait()

    async def stop(self) -> None:
        if self.task is None:
            return
        if not self.stopping:
            self.stopping = True
            self.task.cancel()
        await asyncio.wait({self.task})


_runs: dict[str, Run] = {}


def get(conv_id: str) -> Run | None:
    return _runs.get(conv_id)


def active_ids() -> list[str]:
    return list(_runs)


def claim(conv_id: str) -> Run:
    if conv_id in _runs:
        raise RunBusyError("A reply is already running in this chat")
    run = _runs[conv_id] = Run(conv_id)
    return run


def start(run: Run, events: AsyncGenerator[Event, None]) -> None:
    async def _drive() -> None:
        try:
            async for event in events:
                run.publish(event)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.exception("A reply stopped")
            run.publish(("error", {"message": str(exc)}))

    run.task = asyncio.create_task(_drive())
    run.task.add_done_callback(lambda _: run.finish())


async def stop(conv_id: str) -> bool:
    run = _runs.get(conv_id)
    if run is None or run.task is None:
        return False
    await run.stop()
    return True


async def stop_all() -> None:
    await asyncio.gather(*(run.stop() for run in list(_runs.values())))
