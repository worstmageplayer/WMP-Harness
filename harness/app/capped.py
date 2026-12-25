import subprocess
import threading
from typing import Any


class TooMuchOutput(RuntimeError):
    pass


class _Reader(threading.Thread):
    def __init__(self, proc: subprocess.Popen[bytes], pipe: Any, limit: int) -> None:
        super().__init__(daemon=True)
        self._proc = proc
        self._pipe = pipe
        self._limit = limit
        self.data = bytearray()
        self.cut = False
        self.start()

    def run(self) -> None:
        with self._pipe:
            while chunk := self._pipe.read1(65536):
                self.data += chunk[: self._limit - len(self.data)]
                if len(self.data) >= self._limit:
                    self.cut = True
                    self._proc.kill()
                    return


def run_capped(
    argv: list[str], *, limit: int, timeout: float, clip: bool = False, stdout: Any = subprocess.PIPE, **options: Any
) -> subprocess.CompletedProcess[bytes]:
    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.PIPE, **options)
    out = _Reader(proc, proc.stdout, limit) if proc.stdout else None
    err = _Reader(proc, proc.stderr, limit)
    try:
        proc.wait(timeout)
    except BaseException:
        proc.kill()
        proc.wait()
        raise
    for reader in filter(None, (out, err)):
        reader.join(5.0)
    if err.cut or (out and out.cut and not clip):
        raise TooMuchOutput(f"{argv[0]} wrote more than {limit // 1_000_000} MB of output, so it was stopped.")
    code = 0 if out and out.cut else proc.returncode
    return subprocess.CompletedProcess(argv, code, bytes(out.data) if out else b"", bytes(err.data))
