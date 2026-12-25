import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote

import httpx

HARNESS_DIR = Path(__file__).resolve().parents[1]
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import activity, config, database as db, docker_control, history, llm_client, sandbox, system_monitor, tools, trash
from app.main import app
from app.routes import common, server, workspace

REPO_ROOT = HARNESS_DIR.parent


def _run(coro):
    return asyncio.run(coro)


class DockerStatusShapeTests(unittest.TestCase):
    def _status(self, rc: int, stdout: str, stderr: str) -> dict:
        with mock.patch.object(docker_control, "_run_cmd", mock.AsyncMock(return_value=(rc, stdout, stderr))):
            return _run(docker_control.get_container_status())

    def test_docker_missing(self):
        self.assertEqual(
            self._status(127, "", "Command not found: docker"),
            {
                "failed": False,
                "state": "docker_unavailable",
                "running": False,
                "available": False,
                "status_text": "Docker daemon unavailable",
                "detail": "Command not found: docker",
                "image": None,
                "container_id": None,
                "started_at": None,
            },
        )

    def test_container_not_created(self):
        self.assertEqual(
            self._status(1, "", "Error: No such object: wmp-llama-server"),
            {
                "failed": False,
                "state": "not_created",
                "running": False,
                "available": True,
                "status_text": "Stopped (not created)",
                "detail": "llama-server container is not running.",
                "image": None,
                "container_id": None,
                "started_at": None,
            },
        )

    def test_other_inspect_failure(self):
        self.assertEqual(
            self._status(2, "", ""),
            {
                "failed": False,
                "state": "docker_unavailable",
                "running": False,
                "available": False,
                "status_text": "Docker check failed",
                "detail": "docker inspect exited with code 2",
                "image": None,
                "container_id": None,
                "started_at": None,
            },
        )

    def test_bad_json(self):
        self.assertEqual(
            self._status(0, "not json", ""),
            {
                "failed": False,
                "state": "docker_unavailable",
                "running": False,
                "available": False,
                "status_text": "Invalid docker inspect output",
                "detail": "not json",
                "image": None,
                "container_id": None,
                "started_at": None,
            },
        )

    def test_exited_container(self):
        payload = {
            "Id": "abcdef1234567890",
            "State": {"Status": "exited", "Running": False, "ExitCode": 3, "StartedAt": "x"},
            "Config": {"Image": "img"},
        }
        self.assertEqual(
            self._status(0, json.dumps(payload), ""),
            {
                "failed": True,
                "state": "exited",
                "running": False,
                "available": True,
                "status_text": "Exited (3)",
                "detail": "Exited (3)",
                "image": "img",
                "container_id": "abcdef123456",
                "started_at": "x",
            },
        )

    def test_only_real_failures_count_as_failed(self):
        for code, restarts, failed in ((0, 0, False), (1, 0, True), (137, 0, False), (255, 0, False), (137, 3, True)):
            with self.subTest(code=code, restarts=restarts):
                payload = {"State": {"Status": "exited", "ExitCode": code}, "RestartCount": restarts}
                self.assertEqual(self._status(0, json.dumps(payload), "")["failed"], failed)


class PatientAnswerTests(unittest.IsolatedAsyncioTestCase):
    async def _body(self, work) -> tuple[object, str]:
        with mock.patch.object(common, "HEARTBEAT_SECONDS", 0.02):
            res = await common.patient(work)
            chunks = [res.body.decode()] if hasattr(res, "body") else [chunk async for chunk in res.body_iterator]
        return res, "".join(chunks)

    async def test_quick_answers_and_errors_keep_their_status(self):
        async def ok():
            return {"n": 1}

        async def broken():
            raise RuntimeError("model is off")

        self.assertEqual(json.loads((await self._body(ok()))[1]), {"n": 1})
        with self.assertRaises(HTTPException) as caught:
            await self._body(broken())
        self.assertEqual((caught.exception.status_code, caught.exception.detail), (503, "model is off"))

    async def test_slow_answers_stay_alive_and_still_parse(self):
        async def slow(fail: bool):
            await asyncio.sleep(0.1)
            if fail:
                raise RuntimeError("model stopped")
            return {"n": 1}

        for fail, expected in ((False, {"n": 1}), (True, {"failed": 503, "detail": "model stopped"})):
            with self.subTest(fail=fail):
                _, text = await self._body(slow(fail))
                self.assertTrue(text.startswith("  "))
                self.assertEqual(json.loads(text), expected)

    async def test_leaving_stops_the_work(self):
        stopped = asyncio.Event()

        async def endless():
            try:
                await asyncio.sleep(60)
            finally:
                stopped.set()

        with mock.patch.object(common, "HEARTBEAT_SECONDS", 0.02):
            res = await common.patient(endless())
            stream = res.body_iterator
            await anext(stream)
            await stream.aclose()
            await asyncio.wait_for(stopped.wait(), 1)


class IdleStopTests(unittest.IsolatedAsyncioTestCase):
    async def _check(self, usages, idle_for=3600.0, state="ready") -> int:
        stop = mock.AsyncMock()
        with (
            mock.patch.object(activity, "get_llama_status", mock.AsyncMock(return_value={"state": state})),
            mock.patch.object(activity, "get_runtime_config", lambda: {"idle_stop_minutes": 15}),
            mock.patch.object(activity, "get_llama_usage", mock.AsyncMock(side_effect=usages)),
            mock.patch.object(activity, "get_container_status", mock.AsyncMock(return_value={"running": True})),
            mock.patch.object(activity, "stop_llama", stop),
            mock.patch.object(activity, "_seen_tokens", None),
            mock.patch.object(activity, "_running_chats", 0),
            mock.patch.object(activity, "_last_used", time.monotonic()),
        ):
            for _ in usages:
                activity._last_used = time.monotonic() - idle_for
                await activity.stop_if_idle()
        return stop.await_count

    async def test_other_apps_keep_the_model_running(self):
        quiet = {"busy": False, "tokens": 10}
        for name, usages, stops in (
            ("quiet", [quiet], 1),
            ("answering another app", [{"busy": True, "tokens": 10}], 0),
            ("used since the last look", [{"busy": True, "tokens": 10}, {"busy": False, "tokens": 90}], 0),
            ("no metrics", [None], 1),
        ):
            with self.subTest(name):
                self.assertEqual(await self._check(usages), stops)
        self.assertEqual(await self._check([quiet], idle_for=60.0), 0)
        self.assertEqual(await self._check([None], state="loading"), 0)


class ComposeActionTests(unittest.TestCase):
    STATUS = {"state": "running", "running": True}
    HAS_IMAGE = [(0, "repo/llama:cuda", ""), (0, "sha256:1", "")]
    IMAGE_CHECK = [
        (("docker", "compose", "config", "--images"), 15.0),
        (("docker", "image", "inspect", "--format", "{{.Id}}", "repo/llama:cuda"), 15.0),
    ]

    def _call(self, fn, results):
        calls = []

        async def fake_run(*args, timeout=30.0):
            calls.append((args, timeout))
            return results.pop(0)

        with (
            mock.patch.object(docker_control, "_run_cmd", fake_run),
            mock.patch.object(docker_control, "get_container_status", mock.AsyncMock(return_value=self.STATUS)),
            mock.patch.object(Path, "mkdir"),
        ):
            return _run(fn()), calls

    def test_start(self):
        out, calls = self._call(docker_control.start_llama, [*self.HAS_IMAGE, (0, "up", "")])
        self.assertEqual(calls, [*self.IMAGE_CHECK, (("docker", "compose", "up", "-d", "llama-server"), 120.0)])
        self.assertEqual(
            out,
            {"ok": True, "action": "start", "exit_code": 0, "stdout": "up", "stderr": "", "status": self.STATUS},
        )

    def test_restart(self):
        out, calls = self._call(docker_control.restart_llama, [*self.HAS_IMAGE, (1, "", "boom")])
        self.assertEqual(
            calls, [*self.IMAGE_CHECK, (("docker", "compose", "up", "-d", "--force-recreate", "llama-server"), 120.0)]
        )
        self.assertEqual(
            out,
            {"ok": False, "action": "restart", "exit_code": 1, "stdout": "", "stderr": "boom", "status": self.STATUS},
        )

    def _first_start(self, pull, results):
        async def start_and_wait():
            out = await docker_control.start_llama()
            active = docker_control.image_download()["active"]
            await asyncio.wait({docker_control._image_task})
            return out, active, docker_control.image_download()

        missing = [(0, "repo/llama:cuda", ""), (1, "", "Error response from daemon: No such image: repo/llama:cuda")]
        self.addCleanup(setattr, docker_control, "_image_error", "")
        with mock.patch.object(docker_control, "_pull_image", mock.AsyncMock(return_value=pull)):
            return self._call(start_and_wait, [*missing, *results])

    def test_first_start_downloads_the_image_in_the_background(self):
        (out, active, after), calls = self._first_start((0, ""), [(0, "up", "")])
        self.assertTrue(out["ok"] and out["downloading_image"] and active)
        self.assertEqual(calls[-1][0], ("docker", "compose", "up", "-d", "llama-server"))
        self.assertEqual(after, {"active": False, "error": ""})

    def test_failed_image_download_keeps_the_reason(self):
        (_, _, after), calls = self._first_start((1, "Pulling\nno space left on device"), [])
        self.assertEqual(len(calls), 2)
        self.assertEqual(after, {"active": False, "error": "no space left on device"})

    def test_stop_falls_back_to_compose_stop(self):
        out, calls = self._call(docker_control.stop_llama, [(1, "", "weird"), (0, "stopped", "")])
        self.assertEqual(
            calls,
            [
                (("docker", "compose", "rm", "-sf", "llama-server"), 45.0),
                (("docker", "compose", "stop", "llama-server"), 30.0),
            ],
        )
        self.assertEqual(out["action"], "stop")
        self.assertTrue(out["ok"])
        self.assertEqual(out["stdout"], "stopped")

    def test_stop_without_docker_does_not_retry(self):
        out, calls = self._call(docker_control.stop_llama, [(127, "", "Command not found: docker")])
        self.assertEqual(len(calls), 1)
        self.assertFalse(out["ok"])


class TokenizeFallbackTests(unittest.TestCase):
    def _tokenize(self, handler, texts):
        transport = httpx.MockTransport(handler)
        real_client = httpx.AsyncClient

        def factory(*args, **kwargs):
            kwargs["transport"] = transport
            return real_client(*args, **kwargs)

        with mock.patch.object(llm_client.httpx, "AsyncClient", factory):
            return _run(llm_client.tokenize_texts(texts))

    def test_exact_counts(self):
        def handler(request):
            body = json.loads(request.content)
            return httpx.Response(200, json={"tokens": list(range(len(body["content"])))})

        self.assertEqual(self._tokenize(handler, ["abc", "", "de"]), ([3, 0, 2], True))

    def test_server_error_falls_back_to_estimate(self):
        texts = ["a" * 38, "", "b" * 76]
        counts, exact = self._tokenize(lambda request: httpx.Response(500), texts)
        self.assertEqual(counts, [10, 0, 20])
        self.assertFalse(exact)

    def test_bad_payload_falls_back_to_estimate(self):
        counts, exact = self._tokenize(lambda request: httpx.Response(200, json={"nope": 1}), ["a" * 38])
        self.assertEqual(counts, [10])
        self.assertFalse(exact)

    def test_all_empty(self):
        self.assertEqual(_run(llm_client.tokenize_texts(["", ""])), ([0, 0], True))


class HistoryMessageTests(unittest.TestCase):
    CONV = {
        "id": "c1",
        "messages": [
            {"id": "m1", "role": "user", "content": "old"},
            {"id": "m2", "role": "assistant", "content": "old reply"},
            {"id": "m3", "role": "user", "content": "look", "attachments": [{"name": "a.txt", "content": "AAA"}]},
            {"id": "m4", "role": "tool", "content": "skip"},
            {"id": "m5", "role": "assistant", "content": "seen"},
            {"id": "m6", "role": "user", "content": "", "attachments": [{"name": "b.txt", "content": "BBB"}]},
        ],
        "active_compaction": {"covered_message_ids": ["m1", "m2"], "summary_markdown": "  summary  "},
    }

    def test_history_with_compaction_and_attachments(self):
        att_a = history.format_attachment_block("a.txt", "AAA")
        att_b = history.format_attachment_block("b.txt", "BBB")
        self.assertEqual(
            history.build_history(self.CONV, " sys "),
            [
                {"role": "system", "content": "sys\n\n[Compacted Conversation Memory]\nsummary"},
                {"role": "user", "content": f"{att_a}\n\nlook"},
                {"role": "assistant", "content": "seen"},
                {"role": "user", "content": att_b},
            ],
        )

    def test_history_stops_at_message(self):
        msgs = history.build_history(self.CONV, "", stop_at_message_id="m5")
        self.assertEqual([m["role"] for m in msgs], ["system", "user"])

    def test_new_user_turn_with_attachments(self):
        att = [{"name": "n.md", "content": "NNN"}]
        att_text = history.format_attachment_block("n.md", "NNN")
        self.assertEqual(history.user_content("hi", att), f"{att_text}\n\nhi")
        self.assertEqual(history.user_content("", att), att_text)


class RouteGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        root = Path(self.tmpdir.name)
        self.ws_dir = root / "workspace"
        self.ws_dir.mkdir()
        (root / "outside.txt").write_text("secret", encoding="utf-8")
        self.patches = [
            mock.patch.object(db, "DATA_DIR", root),
            mock.patch.object(db, "DB_PATH", root / "harness.db"),
            mock.patch.object(db, "WORKSPACE_DIR", self.ws_dir),
            mock.patch.object(tools, "WORKSPACE_DIR", self.ws_dir),
            mock.patch.object(trash, "TRASH_DIR", root / "undo"),
        ]
        for p in self.patches:
            p.start()
        _run(db.init_db())
        self.client = TestClient(app, base_url="http://127.0.0.1")

    def tearDown(self):
        self.client.close()
        for p in self.patches:
            p.stop()
        self.tmpdir.cleanup()

    def test_missing_conversation_is_404_everywhere(self):
        cid = "doesnotexist"
        calls = [
            ("get", f"/api/conversations/{cid}", None),
            ("patch", f"/api/conversations/{cid}", {"title": "x"}),
            ("delete", f"/api/conversations/{cid}", None),
            ("get", f"/api/conversations/{cid}/export", None),
            ("post", f"/api/conversations/{cid}/auto-title", None),
            ("post", f"/api/conversations/{cid}/context", {}),
            ("post", f"/api/conversations/{cid}/compact/analyze", {}),
            ("post", f"/api/conversations/{cid}/compact/preview", {}),
            ("post", f"/api/conversations/{cid}/compact/apply", {}),
            ("post", f"/api/conversations/{cid}/compact/undo", {}),
            ("post", f"/api/conversations/{cid}/chat", {"message": "hi"}),
            ("post", f"/api/conversations/{cid}/messages/m1/continue", {}),
        ]
        for method, url, body in calls:
            with self.subTest(url=url, method=method):
                kwargs = {"json": body} if body is not None else {}
                res = getattr(self.client, method)(url, **kwargs)
                self.assertEqual(res.status_code, 404)
                self.assertEqual(res.json(), {"detail": "Conversation not found"})

    def test_workspace_paths_stay_inside_workspace(self):
        (self.ws_dir / "ok.txt").write_text("hello", encoding="utf-8")
        self.assertEqual(self.client.get("/api/workspace/files/ok.txt").text, "hello")
        for method in ("get", "delete"):
            with self.subTest(method=method):
                res = getattr(self.client, method)("/api/workspace/files/..%2Foutside.txt")
                self.assertEqual(res.status_code, 400)
                res = getattr(self.client, method)("/api/workspace/files/missing.txt")
                self.assertEqual(res.status_code, 404)
                self.assertEqual(res.json(), {"detail": "File not found"})
        self.assertTrue(self.client.delete("/api/workspace/files/ok.txt").json()["deleted"])
        self.assertFalse((self.ws_dir / "ok.txt").exists())
        self.assertTrue((Path(self.tmpdir.name) / "outside.txt").exists())

    def test_upload_size_limit(self):
        with mock.patch.object(workspace, "MAX_UPLOAD_BYTES", 8):
            for url in ("/api/attachments/extract", "/api/workspace/upload"):
                with self.subTest(url=url):
                    res = self.client.post(url, files={"file": ("big.txt", b"x" * 9, "text/plain")})
                    self.assertEqual(res.status_code, 413)
                    self.assertEqual(res.json(), {"detail": "File exceeds 0 MB upload limit"})
            res = self.client.post("/api/workspace/upload", files={"file": ("small.txt", b"x" * 8, "text/plain")})
            self.assertEqual(res.json(), {"path": "small.txt", "size": 8})

    def test_sandbox_error_mapping(self):
        cases = [
            (FileNotFoundError("gone"), 404),
            (sandbox.SandboxPolicyError("nope"), 403),
            (ValueError("bad"), 400),
        ]
        for exc, code in cases:
            with self.subTest(exc=type(exc).__name__):
                with mock.patch.object(sandbox, "get_handoff_diff", side_effect=exc):
                    res = self.client.get("/api/sandbox/handoff/r1/diff")
                self.assertEqual((res.status_code, res.json()), (code, {"detail": str(exc)}))
                with mock.patch.object(sandbox, "merge_handoff", side_effect=exc):
                    res = self.client.post("/api/sandbox/handoff/r1/merge", json={"confirm": True})
                self.assertEqual((res.status_code, res.json()), (code, {"detail": str(exc)}))
        for exc, code in [(sandbox.SandboxPolicyError("nope"), 400), (FileNotFoundError("gone"), 404)]:
            with self.subTest(prune=type(exc).__name__):
                with mock.patch.object(sandbox, "prune_workbenches", side_effect=exc):
                    res = self.client.post("/api/sandbox/workbench/prune", json={"all": True})
                self.assertEqual((res.status_code, res.json()), (code, {"detail": str(exc)}))

    def test_bad_model_switch_is_400_without_side_effects(self):
        with (
            mock.patch.object(docker_control, "write_env_settings") as write,
            mock.patch.object(docker_control, "restart_llama") as restart,
        ):
            for body in ({"quant": "../x"}, {"quant": "Q4", "model_repo": "no-slash"}):
                with self.subTest(body=body):
                    res = self.client.post("/api/models/switch", json=body)
                    self.assertEqual(res.status_code, 400)
            write.assert_not_called()
            restart.assert_not_called()

    def test_log_stream_headers(self):
        async def fake_logs(tail=200, get_progress=None):
            yield "line one"

        with mock.patch.object(server, "stream_llama_logs", fake_logs):
            res = self.client.get("/api/docker/logs?tail=5")
        self.assertEqual(res.headers["cache-control"], "no-cache")
        self.assertEqual(res.headers["x-accel-buffering"], "no")
        self.assertIn('event: log\ndata: {"line": "line one"}', res.text)
        self.assertIn("event: done", res.text)

    def test_export_works_for_every_alphabet(self):
        for title, ascii_part in (("Plan A", "Plan_A.md"), ("日本語の質問", None), ("Привет", None)):
            with self.subTest(title=title):
                cid = self.client.post("/api/conversations", json={"title": title}).json()["id"]
                res = self.client.get(f"/api/conversations/{cid}/export")
                self.assertEqual(res.status_code, 200)
                header = res.headers["content-disposition"]
                self.assertIn(f'filename="{ascii_part or cid + ".md"}"', header)
                self.assertIn(f"filename*=UTF-8''{quote(title.replace(' ', '_'))}.md", header)

    def test_empty_kill_request_is_400(self):
        res = self.client.post("/api/system/kill", json={"pids": []})
        self.assertEqual(res.status_code, 400)

    def test_killing_the_harness_itself_is_refused(self):
        res = self.client.post("/api/system/kill", json={"pids": [os.getpid()]})
        self.assertEqual(res.status_code, 403)
        self.assertEqual(res.json()["detail"]["refused"][0]["pid"], os.getpid())


class ProcessGuardTests(unittest.TestCase):
    def _classify(self, **overrides):
        args = {
            "pid": 4242,
            "ppid": 100,
            "name": "someapp",
            "exe": "/usr/bin/someapp",
            "cmdline": ["someapp"],
            "uid": 1000,
            "current_uid": 1000,
            "self_and_ancestors": {10, 11},
        }
        args.update(overrides)
        return system_monitor._classify_protection(**args)

    def test_protection_rules(self):
        self.assertEqual(self._classify(), (False, None))
        self.assertTrue(self._classify(pid=1)[0])
        self.assertTrue(self._classify(pid=11)[0])
        self.assertTrue(self._classify(ppid=2)[0])
        self.assertTrue(self._classify(uid=0)[0])
        self.assertTrue(self._classify(uid=None)[0])
        self.assertTrue(self._classify(name="pipewire", exe="")[0])
        self.assertTrue(self._classify(name="systemd-logind", exe="")[0])
        self.assertTrue(
            self._classify(name="python3", cmdline=["python3", "-m", "uvicorn", "app.main:app"])[0]
        )

    def test_terminate_refuses_before_signalling_anything(self):
        with mock.patch("psutil.Process.send_signal") as send:
            with self.assertRaises(system_monitor.ProtectedProcessError) as ctx:
                _run(system_monitor.terminate_pids([1, os.getpid()]))
        send.assert_not_called()
        self.assertEqual({r["pid"] for r in ctx.exception.refused}, {1, os.getpid()})


class FetchUrlGuardTests(unittest.TestCase):
    def test_blocks_local_and_non_http(self):
        for url in ("http://127.0.0.1:8080/v1", "http://localhost/x", "http://[::1]/", "http://llama-server:8080/"):
            with self.subTest(url=url):
                self.assertEqual(
                    _run(tools.execute_tool("fetch_url", {"url": url})),
                    "Error: Fetching local/internal network addresses is blocked.",
                )
        self.assertEqual(
            _run(tools.execute_tool("fetch_url", {"url": "file:///etc/passwd"})),
            "Error: URL must start with http:// or https://",
        )


class EnvFileTests(unittest.TestCase):
    def test_values_are_read_like_docker_reads_them(self):
        text = (
            "A=8080 # port\nB='x # y' # note\nC=\"say \\\"hi\\\"\"\nD=a#b\nE=\nF= # nothing\n"
            "export G=--spec-type draft-mtp\n#H=1\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_text(text)
            values = config.parse_env_file(path)
        self.assertEqual(
            values,
            {"A": "8080", "B": "x # y", "C": 'say "hi"', "D": "a#b", "E": "", "F": "", "G": "--spec-type draft-mtp"},
        )


class LogLineTests(unittest.TestCase):
    def test_very_long_lines_and_progress_updates(self):
        async def read():
            stream = asyncio.StreamReader()
            stream.feed_data(b"first\r\n10%\r20%\r30%\n" + b"x" * 200_000 + b"\nlast")
            stream.feed_eof()
            return [line async for line in docker_control._log_lines(stream)]

        lines = asyncio.run(read())
        self.assertEqual(lines[:2] + lines[-1:], ["first", "30%", "last"])
        self.assertEqual(sum(len(line) for line in lines[2:-1]), 200_000)


class LocalhostBindingTests(unittest.TestCase):
    def test_launch_binds_loopback(self):
        text = (REPO_ROOT / "launch.sh").read_text(encoding="utf-8")
        self.assertIn("--host 127.0.0.1", text)
        self.assertNotIn("0.0.0.0", text)

    def test_compose_ports_bind_loopback(self):
        lines = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8").splitlines()
        ports = [ln.strip() for ln in lines if ln.strip().startswith('- "') and ":" in ln and "${" in ln]
        self.assertTrue(ports)
        for port in ports:
            self.assertTrue(port.startswith('- "127.0.0.1:'), port)


class SandboxRunTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        root = Path(self.tmpdir.name)
        self.ws_dir = root / "workspace"
        self.wb_dir = root / "workbench"
        (self.wb_dir / "r1").mkdir(parents=True)
        self.patches = [
            mock.patch.object(config, "WORKSPACE_DIR", self.ws_dir),
            mock.patch.object(config, "WORKBENCH_DIR", self.wb_dir),
            mock.patch.object(config, "SANDBOX_POLICY_PATH", root / "policy.json"),
            mock.patch("shutil.which", side_effect=lambda n: f"/usr/bin/{n}"),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmpdir.cleanup()

    def _instead_of_bwrap(self, script):
        cmd = mock.Mock(return_value=["/bin/sh", "-c", script])
        return mock.patch.multiple(sandbox.runner, build_python_bwrap_cmd=cmd, build_shell_bwrap_cmd=cmd)

    def _python(self, script, **kwargs):
        with self._instead_of_bwrap(script):
            return _run(sandbox.run_python_sandboxed("print(1)", workspace_dir=self.ws_dir, **kwargs))

    def test_python_output_is_truncated(self):
        out = self._python("printf %010001d 0; printf %04001d 0 >&2")
        self.assertEqual(out["exit_code"], 0)
        self.assertEqual(out["stdout"], sandbox.output.clip("0" * 10001, 10000))
        self.assertEqual(out["stderr"], sandbox.output.clip("0" * 4001, 4000))
        self.assertEqual(list(self.ws_dir.glob("*.py")), [])

    def test_long_output_keeps_its_start_and_its_end(self):
        out = self._python("echo first; head -c 3000000 /dev/zero | tr '\\0' x; echo; echo last; exit 3")
        self.assertEqual(out["exit_code"], 3)
        self.assertTrue(out["stdout"].startswith("first\n"))
        self.assertTrue(out["stdout"].endswith("x\nlast\n"))
        self.assertIn("characters of output omitted", out["stdout"])
        self.assertLess(len(out["stdout"]), 11000)

    def test_endless_output_is_stopped(self):
        with mock.patch.object(sandbox.output, "MAX_OUTPUT_BYTES", 5_000_000):
            started = time.monotonic()
            out = self._python("exec yes", timeout=30)
        self.assertLess(time.monotonic() - started, 10)
        self.assertIn("Stopped because it printed more than", out["stopped"])
        self.assertIsNone(out["exit_code"])
        self.assertTrue(out["stdout"].startswith("y\ny\n"))
        self.assertNotIn("ran in full", out["stdout"])

    def test_bwrap_failure_is_fail_closed(self):
        with self.assertRaises(sandbox.SandboxUnavailableError):
            self._python("echo 'bwrap: setting up uid map: Permission denied' >&2; exit 1")
        with self._instead_of_bwrap("echo \"bwrap: Can't mount proc\" >&2; exit 1"):
            with self.assertRaises(sandbox.SandboxUnavailableError):
                _run(sandbox.sandbox_shell("r1", "ls"))

    def test_timeout_keeps_the_output(self):
        out = self._python("echo so far; exec sleep 30", timeout=1)
        self.assertEqual(out["stopped"], "Timed out after 1 seconds. This is what it printed until then.")
        self.assertEqual((out["exit_code"], out["stdout"]), (None, "so far\n"))

    def test_shell_output(self):
        with self._instead_of_bwrap("printf %016001d 0"):
            out = _run(sandbox.sandbox_shell("r1", "ls", timeout=500))
            self.assertEqual(sandbox.runner.build_shell_bwrap_cmd.call_args.kwargs["timeout"], 90)
        self.assertEqual(out["repo_name"], "r1")
        self.assertEqual(out["stdout"], sandbox.output.clip("0" * 16001, 16000))
        self.assertEqual(out["stderr"], "")


if __name__ == "__main__":
    unittest.main()
