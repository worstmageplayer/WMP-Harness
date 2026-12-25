import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Iterator

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL = "Test-Model"
REPO = "acme/Test-Model-GGUF"
QUANT = "Q4_K_M"
SNAPSHOT = "a" * 40
THINK_TEMPLATE = "{% if reasoning_effort not in ['low', 'medium', 'high'] %}{% endif %}"

FAKE_DOCKER = r"""#!/bin/bash
D="$(dirname "$0")/../docker"
echo "$*" >> "$D/calls"
case "$1" in
  inspect)
    [ -e "$D/broken" ] && { echo "Cannot connect to the Docker daemon" >&2; exit 1; }
    case "$(cat "$D/state")" in
      running) echo '{"Id":"0123456789abcdef","State":{"Status":"running","Running":true,"ExitCode":0,"StartedAt":"2026-01-01T00:00:00Z"},"Config":{"Image":"llama"}}';;
      crashed) echo '{"Id":"0123456789abcdef","State":{"Status":"exited","Running":false,"ExitCode":1},"RestartCount":3,"Config":{"Image":"llama"}}';;
      *) echo "Error: No such object: wmp-llama-server" >&2; exit 1;;
    esac;;
  image) echo sha256:1;;
  logs)
    echo "main: loading model"; echo "main: server is listening"
    for a in "$@"; do [ "$a" = "-f" ] && exec sleep 600; done;;
  compose)
    case "$2" in
      config) echo llama:latest;;
      up) echo running > "$D/state";;
      rm|stop) echo gone > "$D/state";;
    esac;;
esac
exit 0
"""

FAKE_NVIDIA_SMI = r"""#!/bin/bash
case "$1" in
  --query-gpu=*) echo "Test GPU, 12, 9000, 24000, 45, 80.5, 350, 350";;
  --query-compute-apps=*) cat "$(dirname "$0")/../gpu_apps";;
esac
exit 0
"""


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_for(check: Callable[[], Any], what: str, timeout: float = 15.0) -> Any:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError(f"Timed out waiting for {what}")


def reply(
    text: str = "",
    *,
    think: str = "",
    tools: list[tuple[str, Any]] | None = None,
    finish: str | None = None,
    hold: bool = False,
    fail: tuple[int, str] | None = None,
    cut: bool = False,
) -> dict[str, Any]:
    return {"text": text, "think": think, "tools": tools or [], "finish": finish, "hold": hold, "fail": fail, "cut": cut}


class FakeLlama:
    def __init__(self, is_running: Callable[[], bool]) -> None:
        self.replies: list[dict[str, Any]] = []
        self.answers: list[Any] = []
        self.requests: list[dict[str, Any]] = []
        self.keys: list[str | None] = []
        self.release = threading.Event()
        self.holding = threading.Event()
        self.vision = False
        self.loading = False
        self._calls = 0
        llama = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: Any) -> None:
                pass

            def _json(self, data: Any, status: int = 200) -> None:
                body = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                if not is_running():
                    self.close_connection = True
                elif self.path == "/health":
                    self._json({"status": "loading"} if llama.loading else {"status": "ok"}, 503 if llama.loading else 200)
                elif self.path == "/props":
                    self._json(
                        {
                            "default_generation_settings": {"n_ctx": 32768},
                            "modalities": {"vision": llama.vision},
                            "chat_template": THINK_TEMPLATE,
                            "model_alias": MODEL,
                        }
                    )
                else:
                    self._json({}, 404)

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if not is_running():
                    self.close_connection = True
                elif self.path == "/tokenize":
                    self._json({"tokens": list(range(max(1, len(body["content"]) // 4)))})
                elif body.get("stream"):
                    llama.requests.append(body)
                    llama.keys.append(self.headers["Authorization"])
                    try:
                        llama._stream(self, body)
                    except OSError:
                        pass
                else:
                    llama.requests.append(body)
                    answer = llama.answers.pop(0) if llama.answers else "Short title"
                    if isinstance(answer, int):
                        self._json({"error": "failed"}, answer)
                        return
                    content = answer if isinstance(answer, str) else json.dumps(answer)
                    self._json({"choices": [{"message": {"content": content}, "finish_reason": "stop"}], "usage": {}})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def _stream(self, handler: BaseHTTPRequestHandler, body: dict[str, Any]) -> None:
        plan = self.replies.pop(0) if self.replies else reply("Hello there.")
        if plan["fail"]:
            status, text = plan["fail"]
            handler.send_response(status)
            handler.end_headers()
            handler.wfile.write(text.encode())
            return
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.end_headers()

        def send(data: dict[str, Any]) -> None:
            handler.wfile.write(f"data: {json.dumps(data)}\n\n".encode())
            handler.wfile.flush()

        def delta(finish: str | None = None, **fields: Any) -> dict[str, Any]:
            return {"choices": [{"index": 0, "delta": fields, "finish_reason": finish}]}

        send({"choices": [], "prompt_progress": {"processed": 40, "total": 100, "cache": 10}})
        pieces = 0
        for word in re.findall(r"\S+\s*", plan["think"]):
            send(delta(reasoning_content=word))
            pieces += 1
        words = re.findall(r"\s*\S+\s*?", plan["text"]) if plan["text"] else []
        for idx, word in enumerate(words):
            if plan["hold"] and idx == (len(words) + 1) // 2:
                self.holding.set()
                while not self.release.wait(0.1):
                    handler.wfile.write(b": waiting\n\n")
                    handler.wfile.flush()
                self.release.clear()
            send(delta(content=word))
            pieces += 1
        for idx, (name, args) in enumerate(plan["tools"]):
            self._calls += 1
            raw = args if isinstance(args, str) else json.dumps(args)
            head = {"index": idx, "id": f"call{self._calls}", "function": {"name": name, "arguments": raw[:5]}}
            send(delta(tool_calls=[head]))
            send(delta(tool_calls=[{"index": idx, "function": {"arguments": raw[5:]}}]))
            pieces += 2
        if plan["cut"]:
            return
        finish = plan["finish"] or ("tool_calls" if plan["tools"] else "stop")
        timings = {"prompt_n": 60, "cache_n": 40, "predicted_n": pieces, "predicted_per_second": 50.0, "prompt_per_second": 900.0}
        usage = {"prompt_tokens": 100, "completion_tokens": pieces}
        send({**delta(finish), "timings": timings, "usage": usage})
        handler.wfile.write(b"data: [DONE]\n\n")

    def reset(self) -> None:
        self.replies.clear()
        self.answers.clear()
        self.requests.clear()
        self.release.clear()
        self.holding.clear()
        self.vision = self.loading = False

    def close(self) -> None:
        self.release.set()
        self._server.shutdown()
        self._server.server_close()


class Response:
    def __init__(self, status: int, headers: Any, body: bytes) -> None:
        self.status = status
        self.headers = headers
        self.body = body

    @property
    def text(self) -> str:
        return self.body.decode("utf-8")

    def json(self) -> Any:
        return json.loads(self.body)


class LiveHarness:
    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="wmp_live_")
        self.home = Path(self._tmp.name).resolve()
        self.root = self.home / "wmp"
        self.data = self.root / "data"
        self.docker_dir = self.home / "docker"
        self.bin = self.home / "bin"
        for folder in (self.data, self.docker_dir, self.bin):
            folder.mkdir(parents=True)
        shutil.copytree(REPO_ROOT / "harness" / "app", self.root / "harness" / "app", ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("docker-compose.yml", ".env.example"):
            shutil.copy(REPO_ROOT / name, self.root / name)
        for name, script in (("docker", FAKE_DOCKER), ("nvidia-smi", FAKE_NVIDIA_SMI)):
            (self.bin / name).write_text(script)
            (self.bin / name).chmod(0o755)
        (self.home / "gpu_apps").write_text("")
        self.set_docker("running")
        self.llama = FakeLlama(lambda: (self.docker_dir / "state").read_text().strip() == "running")
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.model_file = self.add_model(REPO, QUANT)
        self.env = {
            "MODEL_REPO": REPO,
            "MODEL_QUANT": QUANT,
            "MODEL_ALIAS": MODEL,
            "CTX_SIZE": "32768",
            "WEB_PORT": str(self.port),
            "LLAMA_PORT": str(self.llama.port),
            "LLAMA_EXTRA_ARGS": "--lazy-mode on",
            "MODEL_FILE": self.model_file,
            "MMPROJ_FILE": "",
        }
        (self.root / ".env").write_text("".join(f"{key}={value}\n" for key, value in self.env.items()))
        self._proc: subprocess.Popen[bytes] | None = None
        self.start()

    def set_docker(self, state: str) -> None:
        (self.docker_dir / "state").write_text(state)

    def docker_calls(self) -> list[str]:
        path = self.docker_dir / "calls"
        return path.read_text().splitlines() if path.exists() else []

    def read_env(self) -> dict[str, str]:
        lines = (self.root / ".env").read_text().splitlines()
        return dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))

    def add_model(self, repo: str, quant: str) -> str:
        cache = self.root / "models" / f"models--{repo.replace('/', '--')}"
        name = f"{repo.split('/')[1].removesuffix('-GGUF')}-{quant}.gguf"
        blob = cache / "blobs" / f"{abs(hash((repo, quant))):064x}"
        link = cache / "snapshots" / SNAPSHOT / name
        for path in (blob, link, cache / "refs" / "main"):
            path.parent.mkdir(parents=True, exist_ok=True)
        blob.write_bytes(b"GGUF" + b"\0" * 4096)
        link.symlink_to(os.path.relpath(blob, link.parent))
        (cache / "refs" / "main").write_text(SNAPSHOT)
        return str(link.relative_to(self.root / "models"))

    def start(self) -> None:
        env = {
            "PATH": f"{self.bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
            "HOME": str(self.home),
            "LANG": "C.UTF-8",
            "HTTP_PROXY": "http://127.0.0.1:9",
            "HTTPS_PROXY": "http://127.0.0.1:9",
            "NO_PROXY": "127.0.0.1,localhost",
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        env.update({key: value for key, value in os.environ.items() if key.startswith("COVERAGE_")})
        self.log = self.home / "server.log"
        command = [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(self.port), "--timeout-graceful-shutdown", "3"]
        with open(self.log, "ab") as log:
            self._proc = subprocess.Popen(command, cwd=self.root / "harness", env=env, stdout=log, stderr=log, start_new_session=True)
        try:
            wait_for(self._answers, "the harness to start", 30)
        except AssertionError:
            raise AssertionError(self.log.read_text()[-3000:]) from None

    def _answers(self) -> bool:
        try:
            return self.request("GET", "/api/compare").status == 200
        except OSError:
            return False

    def stop(self, sig: int = signal.SIGTERM) -> None:
        if self._proc and self._proc.poll() is None:
            self._proc.send_signal(sig)
            try:
                self._proc.wait(10)
            except subprocess.TimeoutExpired:
                os.killpg(self._proc.pid, signal.SIGKILL)
                self._proc.wait(5)

    @property
    def pid(self) -> int:
        return self._proc.pid

    def exited(self) -> bool:
        return self._proc is None or self._proc.poll() is not None

    def close(self) -> None:
        self.llama.release.set()
        self.stop()
        self.llama.close()
        self._tmp.cleanup()

    def _open(self, method: str, path: str, body: Any, raw: bytes | None, headers: dict[str, str] | None) -> Any:
        data = raw if raw is not None else None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.url + path, data=data, method=method, headers={"Content-Type": "application/json", **(headers or {})})
        return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=60)

    def request(
        self, method: str, path: str, body: Any = None, *, raw: bytes | None = None, headers: dict[str, str] | None = None
    ) -> Response:
        try:
            with self._open(method, path, body, raw, headers) as res:
                return Response(res.status, res.headers, res.read())
        except urllib.error.HTTPError as exc:
            return Response(exc.code, exc.headers, exc.read())

    def call(self, method: str, path: str, body: Any = None) -> Any:
        res = self.request(method, path, body)
        if res.status != 200:
            raise AssertionError(f"{method} {path} answered {res.status}: {res.text[:500]}")
        return res.json()

    def upload(self, path: str, name: str, data: bytes) -> Response:
        head = f'--sep\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\nContent-Type: application/octet-stream\r\n\r\n'
        return self.request(
            "POST", path, raw=head.encode() + data + b"\r\n--sep--\r\n", headers={"Content-Type": "multipart/form-data; boundary=sep"}
        )

    def stream(self, method: str, path: str, body: Any = None) -> Iterator[tuple[str, dict[str, Any]]]:
        with self._open(method, path, body, None, None) as res:
            name = ""
            for line in res:
                text = line.decode("utf-8").rstrip("\n")
                if text.startswith("event: "):
                    name = text[7:]
                elif text.startswith("data: "):
                    yield name, json.loads(text[6:])

    def new_chat(self, **fields: Any) -> str:
        return self.call("POST", "/api/conversations", fields)["id"]

    def chat(self, conv_id: str) -> dict[str, Any]:
        return self.call("GET", f"/api/conversations/{conv_id}")

    def say(self, conv_id: str, message: str, *, tools: list[str] | None = None, **fields: Any) -> list[tuple[str, dict[str, Any]]]:
        body = {"message": message, "enabled_tools": tools or [], **fields}
        return list(self.stream("POST", f"/api/conversations/{conv_id}/chat", body))

    def run_tool(self, conv_id: str, group: str, name: str, args: Any) -> str:
        self.llama.replies[:] = [reply(tools=[(name, args)]), reply("Done.")]
        events = self.say(conv_id, "go", tools=[group])
        return next(data["result"] for event, data in events if event == "tool_result")

    def make_repo(self, name: str, files: dict[str, str]) -> Path:
        repo = self.home / "projects" / name
        for path, text in files.items():
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).write_text(text)
        self.git(repo, "init", "-q", "-b", "main")
        self.git(repo, "config", "user.name", "Tester")
        self.git(repo, "config", "user.email", "tester@example.com")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-qm", "first")
        return repo

    def git(self, repo: Path, *args: str) -> str:
        env = {**os.environ, "HOME": str(self.home)}
        out = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True, env=env)
        return out.stdout.strip()
