import hashlib
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVER = f"""#!{sys.executable}
import http.server, os, sys, time
open("starts.txt", "a").write("x")
time.sleep(0.5)
port = int(sys.argv[sys.argv.index("--port") + 1])
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
    def log_message(self, *args):
        pass
http.server.HTTPServer(("127.0.0.1", port), Handler).serve_forever()
"""


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class ShellScriptTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="wmp_sh_")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in ("launch.sh", "stop.sh", "env.sh"):
            shutil.copy(REPO_ROOT / name, self.root / name)
        (self.root / "harness").mkdir()
        requirements = self.root / "harness" / "requirements.txt"
        requirements.write_text("")
        bin_dir = self.root / ".venv" / "bin"
        bin_dir.mkdir(parents=True)
        (bin_dir / "python").symlink_to(sys.executable)
        self._script(bin_dir / "uvicorn", SERVER)
        (self.root / ".venv" / ".requirements.sha256").write_text(hashlib.sha256(b"").hexdigest())
        self.tools = self.root / "tools"
        self.tools.mkdir()
        env = {k: v for k, v in os.environ.items() if k not in ("WEB_PORT", "LLAMA_PORT")}
        self.env = {**env, "PATH": f"{self.tools}:{env['PATH']}", "no_proxy": "127.0.0.1"}

    def _script(self, path: Path, text: str) -> None:
        path.write_text(text)
        path.chmod(0o755)

    def _start(self, *args: str) -> subprocess.Popen:
        return subprocess.Popen(
            ["bash", *args], cwd=self.root, env=self.env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )

    def _stop_server(self) -> None:
        try:
            os.kill(int((self.root / ".harness.pid").read_text()), signal.SIGTERM)
        except (OSError, ValueError):
            pass

    def test_two_launches_at_once_start_one_server(self) -> None:
        port = _free_port()
        (self.root / ".env").write_text(f'WEB_PORT="{port}" # mine\n')
        self.addCleanup(self._stop_server)
        both = [self._start("launch.sh", "--no-open") for _ in range(2)]
        for proc in both:
            out, err = proc.communicate(timeout=40)
            self.assertEqual(proc.returncode, 0, err)
            self.assertIn(f"http://127.0.0.1:{port}\n", out)
        self.assertEqual((self.root / "harness" / "starts.txt").read_text(), "x")

    def test_stop_only_claims_freed_memory_when_it_worked(self) -> None:
        for code, freed in ((0, True), (1, False)):
            with self.subTest(code=code):
                self._script(self.tools / "docker", f"#!/bin/sh\nexit {code}\n")
                proc = self._start("stop.sh")
                out, err = proc.communicate(timeout=20)
                self.assertEqual((proc.returncode, "freed" in out), (code, freed))
                self.assertEqual("could not be stopped" in err, not freed)


if __name__ == "__main__":
    unittest.main()
