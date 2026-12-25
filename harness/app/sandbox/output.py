import asyncio

MAX_OUTPUT_BYTES = 100 * 1024 * 1024
_CHUNK = 64 * 1024


def clip(text: str, limit: int, note: str = " The program ran in full.") -> str:
    if len(text) <= limit:
        return text
    return _joined(text, text, len(text) - limit, limit, note)


def _joined(start: str, end: str, omitted: int, limit: int, note: str) -> str:
    head = limit // 2
    tail = limit - head
    return f"{start[:head]}\n[... {omitted:,} characters of output omitted here to fit the display limit.{note} ...]\n{end[-tail:]}"


class CappedOutput:
    def __init__(self, limit: int) -> None:
        self.size = 0
        self._limit = limit
        self._keep = limit * 4
        self._head = bytearray()
        self._tail = bytearray()

    @property
    def flooded(self) -> bool:
        return self.size > MAX_OUTPUT_BYTES

    def add(self, chunk: bytes) -> None:
        self.size += len(chunk)
        room = self._keep - len(self._head)
        self._head += chunk[:room]
        self._tail += chunk[room:]
        if len(self._tail) > 2 * self._keep:
            del self._tail[: -self._keep]

    def text(self, note: str) -> str:
        if self.size == len(self._head) + len(self._tail):
            return clip((self._head + self._tail).decode("utf-8", errors="replace"), self._limit, note)
        start = self._head.decode("utf-8", errors="replace")
        end = self._tail.decode("utf-8", errors="replace")
        return _joined(start, end, self.size - self._limit, self._limit, note)

    async def read(self, stream: asyncio.StreamReader, proc: asyncio.subprocess.Process) -> None:
        while chunk := await stream.read(_CHUNK):
            self.add(chunk)
            if self.flooded and proc.returncode is None:
                proc.kill()
