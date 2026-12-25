import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import httpx

HARNESS_DIR = Path(__file__).resolve().parents[1]
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from app import agent, compare, database as db, main, runs
from app.routes import replies

CALL = {"id": "c1", "type": "function", "function": {"name": "run_python", "arguments": '{"code": "1"}'}}


class GatedLlama:
    def __init__(self, steps: list[dict]) -> None:
        self.steps = list(steps)
        self.calls: list[list[dict]] = []
        self.gate = asyncio.Event()
        self.waiting = asyncio.Event()

    async def __call__(self, messages, **kwargs):
        self.calls.append(json.loads(json.dumps(messages)))
        step = self.steps.pop(0)
        for text in step.get("thinking", []):
            yield {"type": "thinking_delta", "text": text}
        for text in step.get("content", []):
            yield {"type": "content_delta", "text": text}
        if step.get("hold"):
            self.waiting.set()
            await self.gate.wait()
        if step.get("error"):
            raise RuntimeError(step["error"])
        yield {
            "type": "completion_end",
            "content": "".join(step.get("content", [])),
            "thinking": "".join(step.get("thinking", [])),
            "finish_reason": "stop",
            "tool_calls": step.get("tools", []),
            "metrics": {"completion_tokens": 3, "gen_sec": 1.0},
        }


class BackgroundReplyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        for attr, value in (("DATA_DIR", root), ("WORKSPACE_DIR", root / "workspace"), ("DB_PATH", root / "t.db")):
            self._patch(db, attr, value)
        self._patch(replies, "get_llama_status", mock.AsyncMock(return_value={"state": "ready", "n_ctx": 32768}))
        self.tool = self._patch(agent, "execute_tool", mock.AsyncMock(return_value="42"))
        await db.init_db()
        self.conv_id = (await db.create_conversation(title="t", preset="thinking"))["id"]
        self.base = f"/api/conversations/{self.conv_id}"
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://127.0.0.1")
        self.addAsyncCleanup(self.http.aclose)
        self.addAsyncCleanup(runs.stop_all)

    def _patch(self, target, attr, value):
        patcher = mock.patch.object(target, attr, value)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def _llama(self, *steps: dict) -> GatedLlama:
        return self._patch(agent, "stream_chat_completion", GatedLlama(list(steps)))

    def _send(self) -> asyncio.Task:
        return asyncio.create_task(self.http.post(f"{self.base}/chat", json={"message": "hi"}))

    async def _reply(self) -> dict:
        return (await db.get_conversation(self.conv_id))["messages"][-1]

    async def _continue(self) -> dict:
        reply = await self._reply()
        res = await self.http.post(f"{self.base}/messages/{reply['id']}/continue", json={})
        self.assertEqual(res.status_code, 200, res.text)
        return await self._reply()

    async def test_reply_finishes_after_the_page_goes_away(self) -> None:
        llama = self._llama({"content": ["Hel"], "hold": True})
        page = self._send()
        await llama.waiting.wait()
        page.cancel()
        await asyncio.gather(page, return_exceptions=True)
        self.assertEqual(runs.active_ids(), [self.conv_id])
        task = runs.get(self.conv_id).task
        llama.gate.set()
        await task
        reply = await self._reply()
        self.assertEqual(reply["content"], "Hel")
        self.assertFalse(reply["metrics"]["truncated"])

    async def test_second_page_gets_the_whole_reply_so_far(self) -> None:
        llama = self._llama({"content": ["Hel", "lo"], "hold": True})
        page = self._send()
        await llama.waiting.wait()
        conv = (await self.http.get(self.base)).json()
        self.assertTrue(conv["running"])
        self.assertEqual(conv["messages"][-1]["content"], "")
        follow = asyncio.create_task(self.http.get(f"{self.base}/stream"))
        await asyncio.sleep(0.05)
        llama.gate.set()
        text = (await follow).text
        self.assertIn('{"text": "Hello", "count": 2}', text)
        self.assertIn("event: done", text)
        await page
        self.assertEqual((await self.http.get(f"{self.base}/stream")).status_code, 404)

    async def test_running_reply_is_saved_while_it_is_written(self) -> None:
        self._patch(agent, "CHECKPOINT_SECONDS", 0.0)
        llama = self._llama({"thinking": ["hm"], "content": ["Hel", "lo"], "hold": True})
        page = self._send()
        await llama.waiting.wait()
        saved = await self._reply()
        self.assertEqual((saved["content"], saved["thinking"]), ("Hello", "hm"))
        self.assertEqual(saved["metrics"]["stop_reason"], "interrupted")
        self.assertEqual(saved["metrics"]["run"]["tokens"], 3)
        resume = await db.get_message_continuation(self.conv_id, saved["id"])
        self.assertEqual(resume["partial"]["content"], "Hello")
        self.assertEqual(resume["thinking_parts"], [])
        llama.gate.set()
        await page
        reply = await self._reply()
        self.assertEqual(reply["id"], saved["id"])
        self.assertFalse(reply["metrics"]["truncated"])
        self.assertEqual(reply["metrics"]["run"]["tokens"], 3)

    async def test_one_reply_at_a_time(self) -> None:
        llama = self._llama({"content": ["a"], "hold": True})
        page = self._send()
        await llama.waiting.wait()
        self.assertEqual((await self.http.post(f"{self.base}/chat", json={"message": "again"})).status_code, 409)
        self.assertEqual((await self.http.post(f"{self.base}/compact/apply", json={})).status_code, 409)
        llama.gate.set()
        await page
        self.assertEqual(len((await db.get_conversation(self.conv_id))["messages"]), 2)

    async def test_stop_keeps_the_text_and_continue_resumes_it(self) -> None:
        llama = self._llama(
            {"thinking": ["hm"], "tools": [CALL]}, {"content": ["Half"], "hold": True}, {"content": [" done"]}
        )
        page = self._send()
        await llama.waiting.wait()
        self.assertEqual((await self.http.post(f"{self.base}/stop")).json(), {"stopped": True})
        self.assertIn('"stop_reason": "stopped"', (await page).text)
        reply = await self._reply()
        self.assertEqual((reply["content"], reply["metrics"]["stop_reason"]), ("Half", "stopped"))
        self.assertEqual(reply["tool_events"][0]["result"], "42")
        reply = await self._continue()
        self.assertEqual(reply["content"], "Half done")
        self.assertEqual(self.tool.await_count, 1)
        self.assertEqual(llama.calls[-1][-1]["content"], "Half")
        self.assertEqual([m["role"] for m in llama.calls[-1][-3:]], ["assistant", "tool", "assistant"])
        self.assertEqual(llama.calls[-1][-3]["reasoning_content"], "hm")

    async def test_error_after_tool_work_can_be_continued(self) -> None:
        llama = self._llama({"tools": [CALL]}, {"error": "context is full"}, {"content": ["ok"]})
        self.assertIn("context is full", (await self._send()).text)
        reply = await self._reply()
        self.assertEqual((reply["metrics"]["stop_reason"], reply["metrics"]["error"]), ("error", "context is full"))
        reply = await self._continue()
        self.assertEqual(reply["content"], "ok")
        self.assertNotIn("error", reply["metrics"])
        self.assertEqual(llama.calls[-1][-1], {"role": "tool", "tool_call_id": "c1", "content": "42"})

    async def test_stop_during_a_tool_marks_it_unfinished(self) -> None:
        started = asyncio.Event()

        async def slow(*_args):
            started.set()
            await asyncio.sleep(60)

        self.tool.side_effect = slow
        self._llama({"tools": [CALL]}, {"content": ["ok"]})
        page = self._send()
        await started.wait()
        await self.http.post(f"{self.base}/stop")
        await page
        reply = await self._reply()
        self.assertEqual(reply["tool_events"][0]["result"], agent.TOOL_CALL_STOPPED)
        self.assertEqual((await self._continue())["content"], "ok")

    async def test_next_turn_sees_earlier_tool_work(self) -> None:
        llama = self._llama({"thinking": ["hm"], "tools": [CALL]}, {"content": ["42"]}, {"content": ["still 42"]})
        await self._send()
        await self._send()
        self.assertEqual([m["role"] for m in llama.calls[-1]], ["system", "user", "assistant", "tool", "assistant", "user"])
        self.assertEqual(llama.calls[-1][3]["content"], "42")

    async def test_deleting_a_chat_stops_its_reply(self) -> None:
        llama = self._llama({"content": ["a"], "hold": True})
        page = self._send()
        await llama.waiting.wait()
        self.assertEqual((await self.http.delete(self.base)).status_code, 200)
        await page
        self.assertEqual(runs.active_ids(), [])
        self.assertIsNone(await db.get_conversation(self.conv_id))

    async def test_chat_waits_while_compare_runs(self) -> None:
        self._patch(compare, "is_running", lambda: True)
        res = await self._send()
        self.assertEqual(res.status_code, 409)
        self.assertEqual(runs.active_ids(), [])

    async def test_thinking_level_uses_the_nearest_supported_one(self) -> None:
        replies.get_llama_status.return_value = {"state": "ready", "n_ctx": 32768, "thinking_levels": ["low", "high", "xhigh"]}
        seen = []

        async def fake(messages, **kwargs):
            seen.append(kwargs.get("reasoning_effort"))
            yield {
                "type": "completion_end", "content": "x", "thinking": "", "finish_reason": "stop",
                "tool_calls": [], "metrics": {},
            }

        self._patch(agent, "stream_chat_completion", fake)
        for body in ({"reasoning_effort": "medium"}, {"reasoning_effort": "low"}, {"enable_thinking": False}):
            await self.http.post(f"{self.base}/chat", json={"message": "hi", **body})
        self.assertEqual(seen, ["high", "low", None])
        bad = await self.http.post(f"{self.base}/chat", json={"message": "hi", "reasoning_effort": "max"})
        self.assertEqual(bad.status_code, 422)

    async def test_image_goes_to_a_vision_model_only(self) -> None:
        image = {"name": "a.jpg", "kind": "image", "data": "data:image/jpeg;base64,AAAA", "width": 32, "height": 32}
        for vision, expected in ((True, list), (False, str)):
            replies.get_llama_status.return_value = {"state": "ready", "n_ctx": 32768, "vision": vision}
            llama = self._llama({"content": ["ok"]})
            await self.http.post(f"{self.base}/chat", json={"message": "what?", "attachments": [image]})
            self.assertIsInstance(llama.calls[0][-1]["content"], expected)
        bad = {**image, "data": "data:image/svg+xml;base64,AAAA"}
        res = await self.http.post(f"{self.base}/chat", json={"message": "x", "attachments": [bad]})
        self.assertEqual(res.status_code, 422)


if __name__ == "__main__":
    unittest.main()
