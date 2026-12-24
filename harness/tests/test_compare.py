import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HARNESS_DIR = Path(__file__).resolve().parents[1]
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from app import compare, sandbox

ENV = {
    "MODEL_REPO": "a/One-GGUF",
    "MODEL_QUANT": "Q4",
    "MODEL_ALIAS": "One",
    "LLAMA_EXTRA_ARGS": "--x 1",
    "MODEL_FILE": "one.gguf",
    "MMPROJ_FILE": "",
}
END = {"type": "completion_end", "thinking": "", "finish_reason": "stop", "tool_calls": []}
METRICS = {"completion_tokens": 20, "gen_tps": 40.0, "prompt_tokens": 100, "prompt_tps": 500.0}


async def _in_process(code, workspace_dir, timeout):
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-c", code, cwd=workspace_dir, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    out, err = await proc.communicate()
    return {"exit_code": proc.returncode, "stdout": out.decode(), "stderr": err.decode()}


def _task(task_id: str) -> compare.Task:
    return next(t for t in compare.TASKS["easy"] if t.id == task_id)


class GradingTests(unittest.TestCase):
    def _grade(self, task_id: str, answer: str = "", files: dict[str, str] | None = None) -> bool:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(sandbox, "run_python_sandboxed", _in_process):
            work = Path(tmp)
            for name, text in {**_task(task_id).files, **(files or {})}.items():
                (work / name).write_text(text)
            return asyncio.run(_task(task_id).check(work, [answer]))

    def test_untouched_files_fail_and_correct_ones_pass(self) -> None:
        fixed = (
            "def median(values):\n    v = sorted(values)\n    m = len(v) // 2\n"
            "    return v[m] if len(v) % 2 else (v[m - 1] + v[m]) / 2\n\n\n"
            "def spread(values):\n    return max(values) - min(values)\n"
        )
        merged = (
            "def merge_ranges(ranges):\n    out = []\n    for s, e in sorted(ranges):\n"
            "        if out and s <= out[-1][1]:\n            out[-1] = (out[-1][0], max(out[-1][1], e))\n"
            "        else:\n            out.append((s, e))\n    return out\n"
        )
        renamed = {n: t.replace("calc_total", "order_total") for n, t in _task("rename").files.items()}
        totals: dict[str, int] = {}
        for row in _task("summarise_csv").files["orders.csv"].splitlines()[1:]:
            _, region, units, price = row.split(",")
            totals[region] = totals.get(region, 0) + int(units) * int(price)
        best = max(totals, key=totals.get)
        summary = {"result.json": json.dumps({"best_region": best, "revenue": totals[best]})}
        for task_id, files in (
            ("fix_bug", {"stats.py": fixed}),
            ("write_function", {"ranges.py": merged}),
            ("rename", renamed),
            ("summarise_csv", summary),
        ):
            with self.subTest(task_id):
                self.assertFalse(self._grade(task_id))
                self.assertTrue(self._grade(task_id, files=files))

    def test_answers(self) -> None:
        log = _task("search_log").files["server.log"].splitlines()
        errors = sum(" ERROR payments " in line for line in log)
        primes = [n for n in range(2, 100_000) if all(n % d for d in range(2, int(n**0.5) + 1))]
        order = {
            "order_id": 7714,
            "customer": "Mira Holt",
            "items": [
                {"name": "lamp", "quantity": 2, "unit_price": 34.5},
                {"name": "rug", "quantity": 1, "unit_price": 120.0},
            ],
            "gift_wrap": False,
        }
        for task_id, answer in (
            ("search_log", f"There are {errors}"),
            ("calculate", f"{sum(primes):,}"),
            ("logic", '["Eli", "Ben", "Dev", "Cleo", "Ana"]'),
            ("exact_format", f"```json\n{json.dumps(order)}\n```"),
            ("remember", "timeout 95, region eu-north"),
            ("long_text", "5831 and 2046"),
        ):
            with self.subTest(task_id):
                self.assertTrue(self._grade(task_id, answer))
                self.assertFalse(self._grade(task_id, "I don't know"))

    def test_exit_before_the_checks_is_a_fail(self) -> None:
        self.assertFalse(self._grade("write_function", files={"ranges.py": "import sys\nsys.exit(0)\n"}))


class CompareRunTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.env = dict(ENV)
        self.switched: list[tuple[str, str]] = []
        self.restarts = 0

        async def switch_model(**kwargs):
            self.switched.append((kwargs["quant"], kwargs["extra_args"]))
            self.env.update(MODEL_QUANT=kwargs["quant"], LLAMA_EXTRA_ARGS=kwargs["extra_args"])
            return {"ok": True}

        async def restart():
            self.restarts += 1

        async def llama(messages, **_kwargs):
            yield {**END, "content": "5831 and 2046", "metrics": METRICS}

        for target, attr, value in (
            (compare, "DATA_DIR", root),
            (compare, "RESULTS_FILE", root / "compare.json"),
            (compare, "stream_chat_completion", llama),
            (compare, "get_llama_status", mock.AsyncMock(return_value={"state": "ready"})),
            (compare.sandbox, "detect_bwrap", lambda: {"available": True}),
            (compare.sandbox, "run_python_sandboxed", _in_process),
            (compare.dc, "get_container_status", mock.AsyncMock(return_value={"available": True, "running": True, "state": "running"})),
            (compare.dc, "read_env_settings", lambda: dict(self.env)),
            (compare.dc, "write_env_settings", self.env.update),
            (compare.dc, "switch_model", switch_model),
            (compare.dc, "restart_llama", restart),
            (compare.model_library, "model_file_for", lambda repo, quant: f"{quant}.gguf" if quant != "Q9" else ""),
            (compare.model_library, "is_pending", lambda repo, quant: False),
            (compare.model_library, "get_profile", lambda repo: {"alias": "One"}),
            (compare.system_monitor, "get_telemetry", mock.AsyncMock(return_value={"gpu": {"available": True, "model_vram_mib": 5000.0}})),
        ):
            patcher = mock.patch.object(target, attr, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addAsyncCleanup(compare.stop)

    def _entry(self, quant: str = "Q2", extra_args: str = "") -> dict:
        return {"repo": "a/One-GGUF", "quant": quant, "extra_args": extra_args}

    async def test_runs_every_entry_then_puts_the_model_back(self) -> None:
        await compare.start([self._entry(), self._entry(extra_args="--fast 1")], 2)
        self.assertTrue(compare.is_running())
        with self.assertRaisesRegex(ValueError, "already running"):
            await compare.start([self._entry()], 1)
        await compare._task
        self.assertEqual(self.switched, [("Q2", ""), ("Q2", "--fast 1")])
        self.assertEqual((self.env, self.restarts), (ENV, 1))
        results = compare.snapshot()["results"]
        self.assertEqual([r["state"] for r in results], ["done", "done"])
        self.assertEqual(results[0]["tasks"]["long_text"]["passed"], 2)
        self.assertEqual(results[0]["tasks"]["fix_bug"], {"passed": 0, "runs": 2, "sec": mock.ANY, "outcomes": ["wrong", "wrong"], "points": [0, 0], "missed": [[], []], "version": 1})
        self.assertEqual((results[0]["gen_tps"], results[0]["prompt_tps"], results[0]["vram_mib"]), (40.0, 500.0, 5000.0))
        self.assertEqual(list((compare.DATA_DIR / "compare-work").iterdir()), [])
        self.assertTrue(compare.delete_result(results[0]["id"]))
        self.assertFalse(compare.delete_result(results[0]["id"]))

    async def test_stop_puts_the_model_back(self) -> None:
        async def slow(messages, **_kwargs):
            await asyncio.sleep(60)
            yield {}

        with mock.patch.object(compare, "stream_chat_completion", slow):
            await compare.start([self._entry()], 1)
            await asyncio.sleep(0.05)
            await compare.stop()
        self.assertEqual((self.env, self.restarts), (ENV, 1))
        self.assertEqual(compare.snapshot()["results"][0]["state"], "stopped")
        self.assertFalse(compare.is_running())

    async def test_a_model_that_fails_to_start_does_not_end_the_run(self) -> None:
        compare.get_llama_status.side_effect = [{"state": "loading"}, {"state": "ready"}]
        compare.dc.get_container_status.side_effect = [
            {"available": True, "running": True},
            {"state": "restarting"},
        ]
        with mock.patch.object(compare.dc, "last_start_error", mock.AsyncMock(return_value="error: unknown argument")):
            await compare.start([self._entry(extra_args="--bad"), self._entry()], 1)
            await compare._task
        results = compare.snapshot()["results"]
        self.assertEqual([(r["state"], r["error"]) for r in results], [("error", "error: unknown argument"), ("done", "")])

    async def test_a_full_context_fails_the_task_but_not_the_model(self) -> None:
        async def full(messages, **_):
            raise RuntimeError('llama-server error (400): {"error":{"type":"exceed_context_size_error"}}')
            yield

        with mock.patch.object(compare, "stream_chat_completion", full):
            await compare.start([{"repo": "a/One-GGUF", "quant": "Q4", "extra_args": ""}], 1)
            await compare._task
        result = compare.snapshot()["results"][-1]
        self.assertEqual(result["state"], "done")
        self.assertEqual({(t["passed"], t["runs"]) for t in result["tasks"].values()}, {(0, 1)})

    async def test_tasks_trim_old_results_to_fit(self) -> None:
        sent = []

        async def llama(messages, **_):
            sent.append(sum(len(m.get("content") or "") for m in messages))
            call = {"id": f"c{len(sent)}", "type": "function", "function": {"name": "run_python", "arguments": "{}"}}
            yield {**END, "content": "", "metrics": METRICS, "tool_calls": [call]}

        async def tokens(texts):
            return [len(t) // 3 for t in texts], True

        with (
            mock.patch.object(compare, "stream_chat_completion", llama),
            mock.patch.object(compare, "execute_tool", mock.AsyncMock(return_value="x" * 9000)),
            mock.patch("app.history.tokenize_texts", tokens),
        ):
            await compare.run_turns(_task("fix_bug"), Path("."), dict.fromkeys(("gen_tokens", "gen_sec", "prompt_tokens", "prompt_sec"), 0.0), 16384, compare.Live(), [])
        self.assertEqual(len(sent), compare.STEP_LIMIT)
        self.assertLess(max(sent), 16384 * 3 * 0.8)

    async def test_too_slow_is_not_a_wrong_answer(self) -> None:
        async def llama(messages, **_kwargs):
            if "locker" not in messages[-1]["content"]:
                await asyncio.sleep(60)
            yield {**END, "content": "no idea", "metrics": METRICS}

        with mock.patch.object(compare, "stream_chat_completion", llama), mock.patch.object(compare, "TASK_SECONDS", 0.02), mock.patch.object(compare, "LONG_TASK_SECONDS", 0.02):
            await compare.start([self._entry()], 1)
            await compare._task
        tasks = compare.snapshot()["results"][0]["tasks"]
        self.assertEqual((tasks["long_text"]["outcomes"], tasks["fix_bug"]["outcomes"]), (["wrong"], ["slow"]))
        self.assertEqual({t["passed"] for t in tasks.values()}, {0})

    async def test_long_tasks_keep_the_points_for_work_done_in_time(self) -> None:
        async def llama(messages, **_kwargs):
            turn = sum(m["role"] == "user" for m in messages)
            if turn > 2 or "stock list" not in messages[1]["content"]:
                await asyncio.sleep(60)
            stock = ["bolts: 12\nbrackets: 8\nhinges: 5\nscrews: 30", "bolts: 12\nbrackets: 8\nscrews: 25"]
            yield {**END, "content": stock[turn - 1], "metrics": METRICS}

        with (
            mock.patch.object(compare, "stream_chat_completion", llama),
            mock.patch.object(compare, "TASK_SECONDS", 0.02),
            mock.patch.object(compare, "LONG_TASK_SECONDS", 0.2),
        ):
            await compare.start([self._entry()], 1)
            self.assertEqual(compare.snapshot()["progress"]["tasks"], len(compare.ALL_TASKS))
            await compare._task
        result = compare.snapshot()["results"][0]
        self.assertEqual(result["state"], "done")
        self.assertEqual(set(result["tasks"]), {t.id for t in compare.ALL_TASKS})
        score = result["tasks"]["changing_rules"]
        self.assertEqual((score["outcomes"], score["points"], score["passed"]), (["slow"], [2], 0))
        self.assertEqual(score["missed"], [[f"The list after message {i}" for i in range(3, 11)]])
        self.assertEqual(result["tasks"]["repair_app"]["points"], [0])

    async def test_live_view_follows_the_model(self) -> None:
        paused, go = asyncio.Event(), asyncio.Event()

        async def llama(messages, **_kwargs):
            yield {"type": "prompt_progress", "processed": 50, "total": 100, "cache": 0}
            if messages[-1]["role"] == "user":
                yield {"type": "thinking_delta", "text": "Let me "}
                yield {"type": "thinking_delta", "text": "look."}
                yield {"type": "content_delta", "text": "\n\n"}
                yield {"type": "tool_call_delta", "name": "run_python"}
                call = {"id": "c", "type": "function", "function": {"name": "run_python", "arguments": '{"code": "\\nprint(5)"}'}}
                yield {**END, "content": "", "metrics": METRICS, "tool_calls": [call]}
                return
            yield {"type": "content_delta", "text": "Five"}
            paused.set()
            await go.wait()
            yield {**END, "content": "Five", "metrics": METRICS}

        output = json.dumps({"exit_code": 0, "stdout": "5\n", "stderr": ""}, indent=2)
        with (
            mock.patch.object(compare, "stream_chat_completion", llama),
            mock.patch.object(compare, "execute_tool", mock.AsyncMock(return_value=output)),
        ):
            await compare.start([self._entry()], 1)
            self.assertEqual(compare.snapshot()["live"]["phase"], "Loading model")
            await paused.wait()
            snap = compare.snapshot()
            self.assertEqual((snap["results"][0]["state"], snap["results"][0]["tasks"]), ("running", {}))
            self.assertEqual(snap["progress"]["task_id"], "fix_bug")
            live = snap["live"]
            self.assertEqual((live["phase"], live["step"], live["tokens"], live["prompt"]), ("Writing", 2, 1, None))
            self.assertIsNotNone(live["attempt_sec"])
            self.assertEqual(
                live["feed"],
                [
                    {"kind": "thinking", "text": "Let me look."},
                    {"kind": "tool", "name": "run_python", "arg": "print(5)", "result": "5"},
                    {"kind": "text", "text": "Five"},
                ],
            )
            compare.request_stop()
            self.assertEqual(compare.snapshot()["live"]["phase"], "Stopping")
            await compare.stop()
        live = compare.snapshot()["live"]
        self.assertEqual((live["phase"], live["attempt_sec"], len(live["feed"])), ("Stopped", None, 3))
        self.assertIsNotNone(live["took_sec"])

    async def test_refuses_a_quant_that_is_not_downloaded(self) -> None:
        with self.assertRaisesRegex(ValueError, "isn't downloaded"):
            await compare.start([self._entry("Q9")], 1)
        self.assertEqual(self.switched, [])

    async def test_flags_and_images_changed_meanwhile_are_kept(self) -> None:
        before = {"LLAMA_EXTRA_ARGS": "--x 1", "MMPROJ_FILE": ""}
        restore = {"env": ENV, "choices": before, "running": True}
        for now, expected in (
            (before, ENV),
            ({**before, "LLAMA_EXTRA_ARGS": "--x 2"}, {**ENV, "LLAMA_EXTRA_ARGS": "--x 2"}),
            ({**before, "MMPROJ_FILE": "eyes.gguf"}, {**ENV, "MMPROJ_FILE": "eyes.gguf"}),
        ):
            with self.subTest(now=now), mock.patch.object(compare.model_library, "server_choices", lambda repo: now):
                self.assertEqual(compare._env_to_restore(restore), expected)
        self.assertEqual(compare._env_to_restore({"env": ENV, "running": True}), ENV)

    async def test_model_is_put_back_after_a_crash(self) -> None:
        compare._save({"results": [{"id": "r", "state": "running"}], "restore": {"env": ENV, "running": True}})
        self.env["MODEL_QUANT"] = "Q2"
        compare.recover()
        self.assertEqual((self.env, self.restarts), (ENV, 0))
        self.assertTrue(compare.is_running())
        self.assertEqual(compare.snapshot()["progress"]["phase"], "restoring")
        await compare._task
        self.assertEqual((self.env, self.restarts), (ENV, 1))
        self.assertEqual(compare.snapshot()["results"][0]["state"], "stopped")
        compare.recover()
        self.assertFalse(compare.is_running())
        self.assertEqual(self.restarts, 1)


if __name__ == "__main__":
    unittest.main()
