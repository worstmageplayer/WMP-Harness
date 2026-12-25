import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from live_harness import QUANT, REPO, LiveHarness, reply, wait_for

CONTRACT_FILE = Path(__file__).resolve().parent / "contracts" / "api.json"
RECORD = os.environ.get("WMP_RECORD_CONTRACT") == "1"
RECORD_ID = re.compile("[0-9a-f]{12}")
KEPT_RULES = ("type", "default", "pattern", "minimum", "maximum", "minLength", "maxLength", "minItems", "maxItems")

PARAMS = {
    "preset": "fast",
    "system_prompt": "Be brief.",
    "enabled_tools": ["get_datetime", "unknown"],
    "temperature": 0.3,
    "top_p": 0.8,
    "top_k": 10,
    "min_p": 0.02,
    "presence_penalty": 0.5,
    "max_tokens": 900,
    "enable_thinking": False,
    "reasoning_effort": "low",
    "max_tool_steps": 7,
}


def shape(value: Any) -> Any:
    if isinstance(value, dict):
        return {"<id>" if RECORD_ID.fullmatch(key) else key: shape(item) for key, item in sorted(value.items())}
    if isinstance(value, list) and value and isinstance(value[0], (dict, list)):
        return [shape(value[0])]
    return "..."


def missing(expected: Any, actual: Any, where: str = "") -> list[str]:
    if isinstance(expected, dict) and isinstance(actual, dict):
        return [
            line
            for key, value in expected.items()
            for line in (missing(value, actual[key], f"{where}/{key}") if key in actual else [f"{where}/{key} is gone"])
        ]
    if isinstance(expected, list) and isinstance(actual, list) and len(expected) == len(actual):
        return [line for one, other in zip(expected, actual) for line in missing(one, other, where)]
    return [] if expected == actual else [f"{where} was {expected}, now {actual}"]


def rules(schema: dict[str, Any], models: dict[str, Any]) -> dict[str, Any]:
    if "$ref" in schema:
        model = models[schema["$ref"].rsplit("/", 1)[1]]
        return {name: field_rules(field, name in model.get("required", []), models) for name, field in sorted(model["properties"].items())}
    out = {key: schema[key] for key in KEPT_RULES if key in schema}
    if "items" in schema:
        out["items"] = rules(schema["items"], models)
    if "anyOf" in schema:
        out["anyOf"] = [rules(option, models) for option in schema["anyOf"]]
    return out


def field_rules(field: dict[str, Any], required: bool, models: dict[str, Any]) -> dict[str, Any]:
    out = rules(field, models)
    return {**out, "required": True} if required else out


def routes(spec: dict[str, Any]) -> dict[str, Any]:
    models = spec["components"]["schemas"]
    out: dict[str, Any] = {}
    for path, methods in spec["paths"].items():
        for method, info in methods.items():
            entry: dict[str, Any] = {}
            for param in info.get("parameters") or []:
                if param["in"] == "query":
                    entry.setdefault("query", {})[param["name"]] = field_rules(param["schema"], param["required"], models)
            for kind, body in (info.get("requestBody") or {}).get("content", {}).items():
                schema = body["schema"]
                refs = [option for option in schema.get("anyOf", [schema]) if "$ref" in option]
                entry["body"] = {"kind": kind, "fields": sorted(rules(refs[0], models))} if "multipart" in kind else rules(refs[0], models)
            out[f"{method.upper()} {path}"] = entry
    return dict(sorted(out.items()))


class ContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.harness = LiveHarness()
        cls.addClassCleanup(cls.harness.close)
        cls.contract = json.loads(CONTRACT_FILE.read_text()) if CONTRACT_FILE.is_file() else {}

    def _matches(self, part: str, actual: dict[str, Any]) -> None:
        if RECORD:
            self.contract[part] = actual
            CONTRACT_FILE.write_text(json.dumps(self.contract, indent=1, sort_keys=True) + "\n")
        self.assertEqual(missing(self.contract[part], actual), [])

    def test_every_address_takes_the_same_input(self) -> None:
        self._matches("routes", routes(self.harness.call("GET", "/openapi.json")))

    def test_every_answer_has_the_same_fields(self) -> None:
        h = self.harness
        conv_id = h.new_chat()
        h.llama.replies = [reply(think="Hm.", tools=[("change_settings", {"changes": {"temperature": 0.4}})]), reply("Done.")]
        events = h.say(conv_id, "Colder please", tools=["harness_settings"])
        change_id = next(data["id"] for name, data in events if name == "settings_change")
        chat = f"/api/conversations/{conv_id}"
        h.llama.answers = [
            {"threads": [{"id": "t1", "title": "T", "turn_indices": [1, 2]}], "questions": [{"id": "q1", "question": "Why?"}]},
            {"sections": [{"id": "t1", "title": "T", "level": "standard", "content": "A fact"}]},
        ]
        analysis = h.call("POST", f"{chat}/compact/analyze", {})
        preview = h.call("POST", f"{chat}/compact/preview", {"threads": [{**analysis["threads"][0], "level": "standard"}]})
        applied = h.call("POST", f"{chat}/compact/apply", {"sections": preview["sections"]})
        repo = h.make_repo("shapes", {"a.txt": "a\n"})
        answers = {
            "POST /compact/analyze": analysis,
            "POST /compact/preview": preview,
            "POST /compact/apply": applied,
            "GET /api/conversations/{id}": h.chat(conv_id),
            "POST /compact/undo": h.call("POST", f"{chat}/compact/undo", {}),
            "POST /context": h.call("POST", f"{chat}/context", {}),
            "PATCH /api/conversations/{id}": h.call("PATCH", chat, {"title": "Named"}),
            "GET /api/conversations": h.call("GET", "/api/conversations"),
            "POST /auto-title": h.call("POST", f"{chat}/auto-title"),
            "GET /api/settings/changes": h.call("GET", f"/api/settings/changes?conversation_id={conv_id}"),
            "GET /api/settings/changes/{id}": h.call("GET", f"/api/settings/changes/{change_id}"),
            "POST /api/settings/changes/{id}/undo": h.call("POST", f"/api/settings/changes/{change_id}/undo"),
            "POST /api/settings/harness": h.call("POST", "/api/settings/harness", {"changes": {"auto_titles": True}}),
            "GET /api/status": h.call("GET", "/api/status"),
            "GET /api/settings": h.call("GET", "/api/settings"),
            "POST /api/settings": h.call("POST", "/api/settings", {"CPU_THREADS": 8, "apply_restart": True}),
            "GET /api/settings/max-context": h.call("GET", "/api/settings/max-context"),
            "GET /api/docker/status": h.call("GET", "/api/docker/status"),
            "POST /api/docker/start": h.call("POST", "/api/docker/start"),
            "GET /api/models": h.call("GET", "/api/models"),
            "POST /api/models/flags": h.call("POST", "/api/models/flags", {"repo": REPO, "extra_args": ""}),
            "POST /api/models/switch": h.call("POST", "/api/models/switch", {"quant": QUANT}),
            "GET /api/compare": h.call("GET", "/api/compare"),
            "GET /api/system/telemetry": {key: "..." for key in h.call("GET", "/api/system/telemetry")},
            "GET /api/system/processes": h.call("GET", "/api/system/processes"),
            "GET /api/system/processes?grouped=false": h.call("GET", "/api/system/processes?grouped=false"),
            "POST /api/sandbox/whitelist/check": h.call("POST", "/api/sandbox/whitelist/check", {"path": str(repo)}),
            "POST /api/sandbox/whitelist": h.call("POST", "/api/sandbox/whitelist", {"path": str(repo)}),
            "POST /api/sandbox/workbench/prune": h.call("POST", "/api/sandbox/workbench/prune", {}),
            "POST /api/workspace/upload": h.upload("/api/workspace/upload", "note.txt", b"hi").json(),
            "GET /api/workspace/files": h.call("GET", "/api/workspace/files"),
            "POST /api/attachments/extract": h.upload("/api/attachments/extract", "note.txt", b"hi").json(),
        }
        self._matches("answers", {name: shape(value) for name, value in answers.items()})


class ServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.harness = LiveHarness()
        self.addCleanup(self.harness.close)

    def _llama(self) -> tuple[str, str]:
        llama = self.harness.call("GET", "/api/status")["llama"]
        return llama["state"], llama["detail"]

    def test_status_follows_the_model_server(self) -> None:
        h = self.harness
        self.assertEqual(self._llama()[0], "ready")
        h.llama.loading = True
        self.assertEqual(self._llama()[0], "loading")
        h.llama.loading = False
        self.assertTrue(h.call("POST", "/api/docker/stop")["ok"])
        self.assertEqual(self._llama(), ("offline", "llama-server is stopped."))
        h.set_docker("crashed")
        self.assertEqual(self._llama()[0], "offline")
        self.assertIn("failed to start", self._llama()[1])
        self.assertTrue(h.call("POST", "/api/docker/start")["ok"])
        self.assertEqual(self._llama()[0], "ready")
        h.call("POST", "/api/docker/restart")
        ups = [call for call in h.docker_calls() if " up " in call]
        self.assertEqual(ups, ["compose up -d llama-server", "compose up -d --force-recreate llama-server"])
        (h.docker_dir / "broken").touch()
        self.assertEqual(h.call("GET", "/api/docker/status")["state"], "docker_unavailable")

    def test_logs_are_streamed_line_by_line(self) -> None:
        lines = []
        for name, data in self.harness.stream("GET", "/api/docker/logs?tail=20"):
            self.assertEqual(name, "log")
            lines.append(data["line"])
            if len(lines) == 2:
                break
        self.assertEqual(lines, ["main: loading model", "main: server is listening"])
        self.assertIn("logs -f --tail 20 wmp-llama-server", self.harness.docker_calls())

    def test_settings_are_written_to_env(self) -> None:
        h = self.harness
        saved = h.call("POST", "/api/settings", {"CTX_SIZE": 16384, "CPU_THREADS": 6})
        self.assertEqual((saved["settings"]["CTX_SIZE"], h.read_env()["CTX_SIZE"], h.read_env()["CPU_THREADS"]), (16384, "16384", "6"))
        self.assertNotIn("restart", saved)
        self.assertEqual(h.read_env()["MODEL_FILE"], h.model_file)
        self.assertTrue(h.call("POST", "/api/settings", {"CTX_SIZE": 8192, "apply_restart": True})["restart"]["ok"])
        self.assertEqual(h.request("POST", "/api/settings", {"CTX_SIZE": 5}).status, 400)
        self.assertEqual(h.read_env()["CTX_SIZE"], "8192")
        h.call("POST", "/api/settings", {"MODEL_QUANT": "Q8_0"})
        self.assertEqual((h.read_env()["MODEL_QUANT"], h.read_env()["MODEL_FILE"]), ("Q8_0", ""))

    def test_models_can_be_switched_flagged_and_removed(self) -> None:
        h = self.harness
        file = h.add_model("acme/Other-GGUF", "Q8_0")
        h.call("POST", "/api/models/flags", {"repo": "acme/Other-GGUF", "extra_args": "--lazy-mode off"})
        self.assertEqual(h.read_env()["LLAMA_EXTRA_ARGS"], "--lazy-mode on")
        rows = {row["repo"]: row for row in h.call("GET", "/api/models")["library"]}
        self.assertEqual({repo: row["active"] for repo, row in rows.items()}, {REPO: True, "acme/Other-GGUF": False})

        switched = h.call("POST", "/api/models/switch", {"model_repo": "acme/Other-GGUF", "quant": "Q8_0"})
        self.assertTrue(switched["ok"])
        env = h.read_env()
        self.assertEqual(
            (env["MODEL_REPO"], env["MODEL_QUANT"], env["MODEL_FILE"], env["LLAMA_EXTRA_ARGS"]),
            ("acme/Other-GGUF", "Q8_0", file, "--lazy-mode off"),
        )
        self.assertEqual(h.request("POST", "/api/models/delete", {"repo": "acme/Other-GGUF", "quant": "Q8_0"}).status, 400)
        h.call("POST", "/api/models/delete", {"repo": REPO, "quant": QUANT})
        self.assertFalse((h.root / "models" / h.model_file).exists())
        h.call("POST", "/api/models/switch", {"model_repo": "acme/Other-GGUF", "quant": "Q2_K"})
        self.assertEqual((h.read_env()["MODEL_QUANT"], h.read_env()["MODEL_FILE"]), ("Q2_K", ""))
        self.assertEqual(h.request("GET", "/api/models/lookup?ref=nope").status, 400)

    def test_compare_runs_and_puts_the_model_back(self) -> None:
        h = self.harness
        if not h.call("GET", "/api/sandbox/status")["bwrap"]["available"]:
            self.skipTest("bubblewrap is not available")
        h.add_model("acme/Other-GGUF", "Q8_0")
        before = h.read_env()
        row = {"repo": "acme/Other-GGUF", "quant": "Q8_0"}
        self.assertEqual(h.request("POST", "/api/compare/start", {"entries": [{**row, "quant": "Q2_K"}]}).status, 400)
        h.llama.replies = [reply("word " * 40, hold=True)]
        self.assertTrue(h.call("POST", "/api/compare/start", {"entries": [row]})["running"])
        self.assertTrue(h.llama.holding.wait(30))
        self.assertEqual(h.read_env()["MODEL_REPO"], "acme/Other-GGUF")
        self.assertTrue(h.call("GET", "/api/status")["comparing"])
        conv_id = h.new_chat()
        for path, body in (
            (f"/api/conversations/{conv_id}/chat", {"message": "hi"}),
            (f"/api/conversations/{conv_id}/compact/analyze", {}),
            (f"/api/conversations/{conv_id}/compact/preview", {"threads": []}),
            ("/api/docker/start", None),
            ("/api/docker/stop", None),
            ("/api/docker/restart", None),
            ("/api/models/vision", {"repo": REPO, "enabled": True}),
            ("/api/settings", {"CTX_SIZE": 4096}),
            ("/api/models/switch", {"quant": QUANT}),
        ):
            with self.subTest(path):
                self.assertEqual(h.request("POST", path, body).status, 409)
        h.call("POST", "/api/compare/stop")
        wait_for(lambda: not h.call("GET", "/api/compare")["running"], "Compare to stop")
        self.assertEqual(h.read_env(), before)
        result = h.call("GET", "/api/compare")["results"][0]
        self.assertEqual((result["repo"], result["quant"], result["state"]), ("acme/Other-GGUF", "Q8_0", "stopped"))
        self.assertEqual(h.call("DELETE", f"/api/compare/results/{result['id']}")["results"], [])
        self.assertEqual(h.request("DELETE", f"/api/compare/results/{result['id']}").status, 404)

        h.llama.reset()
        h.llama.replies = [reply("word " * 40, hold=True)]
        h.call("POST", "/api/compare/start", {"entries": [row]})
        self.assertTrue(h.llama.holding.wait(30))
        h.stop()
        self.assertEqual(h.read_env(), before)

    def test_quit_stops_the_model_and_the_harness(self) -> None:
        h = self.harness
        conv_id = h.new_chat()
        pid_file = h.root / ".harness.pid"
        pid_file.write_text(str(h.pid))
        h.llama.replies = [reply("one two three four", hold=True)]
        events = h.stream("POST", f"/api/conversations/{conv_id}/chat", {"message": "hi"})
        next(events)
        self.assertTrue(h.llama.holding.wait(10))
        self.assertEqual(h.call("POST", "/api/harness/shutdown"), {"status": "shutting_down"})
        wait_for(h.exited, "the harness to quit")
        self.assertFalse(pid_file.exists())
        self.assertEqual((h.docker_dir / "state").read_text().strip(), "gone")
        h.set_docker("running")
        h.start()
        message = h.chat(conv_id)["messages"][-1]
        self.assertEqual((message["content"], message["stop_reason"]), ("one two", "stopped"))


class SystemAndFileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.harness = LiveHarness()
        cls.addClassCleanup(cls.harness.close)

    def _processes(self, query: str = "") -> list[dict[str, Any]]:
        return self.harness.call("GET", f"/api/system/processes{query}")["processes"]

    def test_processes_are_listed_with_gpu_use_and_can_be_ended(self) -> None:
        h = self.harness
        proc = subprocess.Popen(["sleep", "300"])
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        (h.home / "gpu_apps").write_text(f"{proc.pid}, 512\n")
        rows = {row["pid"]: row for row in self._processes("?grouped=false")}
        row = rows[proc.pid]
        self.assertEqual((row["name"], row["vram_mib"], row["is_own_user"]), ("sleep", 512.0, True))
        self.assertTrue(any(proc.pid in group["pids"] for group in self._processes()))
        if row["protected"]:
            self.skipTest(row["protected_reason"])
        ended = h.call("POST", "/api/system/kill", {"pids": [proc.pid]})
        self.assertEqual((ended["signal"], ended["freed_vram_mib_est"]), ("SIGTERM", 512.0))
        self.assertEqual([(r["pid"], r["status"]) for r in ended["results"]], [(proc.pid, "terminated")])
        self.assertIsNotNone(proc.wait(5))

    def test_protected_processes_are_refused(self) -> None:
        res = self.harness.request("POST", "/api/system/kill", {"pids": [1]})
        self.assertEqual((res.status, res.json()["detail"]["refused"][0]["pid"]), (403, 1))
        self.assertEqual(self.harness.request("POST", "/api/system/kill", {"pids": []}).status, 400)

    def test_gpu_and_memory_numbers(self) -> None:
        data = self.harness.call("GET", "/api/system/telemetry")
        gpu = data["gpu"]
        self.assertEqual((gpu["name"], gpu["vram_used_mib"], gpu["vram_total_mib"], gpu["power_w"]), ("Test GPU", 9000.0, 24000.0, 80.5))
        self.assertEqual(len(data["cpu"]["per_core_pct"]), data["cpu"]["cores_logical"])
        self.assertGreater(data["ram"]["total_gb"], 0)

    def test_workspace_files(self) -> None:
        h = self.harness
        self.assertEqual(h.upload("/api/workspace/upload", "a b.txt", b"hello").json(), {"path": "a b.txt", "size": 5})
        self.assertIn("a b.txt", [f["path"] for f in h.call("GET", "/api/workspace/files")["files"]])
        got = h.request("GET", "/api/workspace/files/a%20b.txt")
        self.assertEqual((got.status, got.body), (200, b"hello"))
        h.call("DELETE", "/api/workspace/files/a%20b.txt")
        self.assertEqual(h.request("GET", "/api/workspace/files/a%20b.txt").status, 404)

    def test_the_model_server_gets_a_key(self) -> None:
        h = self.harness
        key = h.call("GET", "/api/docker/api-key")["api_key"]
        self.assertRegex(key, "^[0-9a-f]{48}$")
        self.assertEqual(h.read_env()["LLAMA_API_KEY"], key)
        self.assertEqual(h.call("GET", "/api/docker/api-key")["api_key"], key)
        self.assertNotIn(key, h.request("GET", "/api/status").text)
        h.call("POST", "/api/docker/restart")
        h.say(h.new_chat(), "hi")
        self.assertEqual(h.llama.keys[-1], f"Bearer {key}")

    def test_other_websites_are_refused(self) -> None:
        for headers in ({"Origin": "https://evil.example"}, {"Host": "evil.example"}, {"Sec-Fetch-Site": "cross-site"}):
            with self.subTest(headers):
                self.assertEqual(self.harness.request("POST", "/api/docker/stop", headers=headers).status, 403)

    def test_unknown_things_are_404(self) -> None:
        for method, path, body in (
            ("GET", "/api/conversations/none", None),
            ("PATCH", "/api/conversations/none", {"title": "x"}),
            ("DELETE", "/api/conversations/none", None),
            ("PUT", "/api/conversations/none/params", PARAMS),
            ("POST", "/api/conversations/none/chat", {"message": "x"}),
            ("GET", "/api/conversations/none/stream", None),
            ("GET", "/api/conversations/none/export", None),
            ("POST", "/api/conversations/none/context", {}),
            ("POST", "/api/conversations/none/auto-title", None),
            ("POST", "/api/conversations/none/compact/analyze", {}),
            ("POST", "/api/conversations/none/compact/apply", {}),
            ("POST", "/api/conversations/none/compact/undo", {}),
            ("GET", "/api/settings/changes/none", None),
            ("DELETE", "/api/presets/none", None),
            ("GET", "/api/sandbox/handoff/none/diff", None),
            ("DELETE", "/api/sandbox/whitelist?path=/none", None),
            ("DELETE", "/api/workspace/files/none", None),
        ):
            with self.subTest(f"{method} {path}"):
                self.assertEqual(self.harness.request(method, path, body).status, 404)

    def test_page_and_its_files_are_served(self) -> None:
        page = self.harness.request("GET", "/")
        self.assertIn("text/html", page.headers["content-type"])
        for name in ("app.js", "styles.css", "icon.svg", "vendor/marked.min.js"):
            with self.subTest(name):
                self.assertEqual(self.harness.request("GET", f"/static/{name}").status, 200)


if __name__ == "__main__":
    unittest.main()
