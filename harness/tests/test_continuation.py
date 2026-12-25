import asyncio
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import httpx

HARNESS_DIR = Path(__file__).resolve().parents[1]
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from fastapi.testclient import TestClient

from app import agent, database as db, llm_client
from app.config import PRESETS
from app.main import app


def _sse_body(chunks: list[dict]) -> bytes:
    lines = [f"data: {json.dumps(c)}\n\n" for c in chunks]
    lines.append("data: [DONE]\n\n")
    return "".join(lines).encode()


def _parse_sse(text: str) -> list[tuple[str, dict]]:
    events = []
    for block in text.split("\n\n"):
        name, data = "message", ""
        for line in block.split("\n"):
            if line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:"):
                data += line[5:].strip()
        if data:
            events.append((name, json.loads(data)))
    return events


class FakeLlama:
    def __init__(self, scripted: list[dict]):
        self.scripted = list(scripted)
        self.calls: list[dict] = []

    async def __call__(self, messages, **kwargs):
        self.calls.append({"messages": json.loads(json.dumps(messages)), **kwargs})
        step = self.scripted.pop(0)
        for piece in step.get("thinking_deltas", []):
            yield {"type": "thinking_delta", "text": piece}
        for piece in step.get("content_deltas", []):
            yield {"type": "content_delta", "text": piece}
        raw_thinking = "".join(step.get("thinking_deltas", []))
        raw_content = "".join(step.get("content_deltas", []))
        yield {
            "type": "completion_end",
            "content": raw_content.strip(),
            "thinking": raw_thinking.strip(),
            "raw_content": raw_content,
            "raw_thinking": raw_thinking,
            "finish_reason": step.get("finish_reason", "stop"),
            "tool_calls": step.get("tool_calls", []),
            "metrics": {"completion_tokens": 10, "prompt_tokens": 5},
        }


class StreamPayloadTests(unittest.TestCase):
    def _run_stream(self, chunks, **kwargs):
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["payload"] = json.loads(request.content)
            return httpx.Response(200, content=_sse_body(chunks))

        real_client = httpx.AsyncClient

        def client_factory(*args, **kw):
            kw["transport"] = httpx.MockTransport(handler)
            return real_client(*args, **kw)

        async def collect():
            return [ev async for ev in llm_client.stream_chat_completion([{"role": "user", "content": "hi"}], **kwargs)]

        with mock.patch.object(llm_client.httpx, "AsyncClient", side_effect=client_factory):
            events = asyncio.run(collect())
        return captured["payload"], events

    def test_reports_length_finish_reason_and_keeps_raw_text(self):
        payload, events = self._run_stream(
            [
                {"choices": [{"delta": {"reasoning_content": "step one\n"}, "finish_reason": None}]},
                {"choices": [{"delta": {"reasoning_content": "step two "}, "finish_reason": "length"}]},
            ],
            max_tokens=64,
        )
        end = events[-1]
        self.assertEqual(end["finish_reason"], "length")
        self.assertEqual(end["raw_thinking"], "step one\nstep two ")
        self.assertEqual(end["thinking"], "step one\nstep two")
        self.assertEqual(payload["max_tokens"], 64)
        self.assertNotIn("continue_final_message", payload)

    def test_no_limit_omits_max_tokens_and_continuation_sets_flags(self):
        payload, _ = self._run_stream(
            [{"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}],
            max_tokens=0,
            continue_final_message=True,
        )
        self.assertNotIn("max_tokens", payload)
        self.assertIs(payload["continue_final_message"], True)
        self.assertIs(payload["add_generation_prompt"], False)

    def test_prompt_progress_is_requested_and_reported_until_first_token(self):
        payload, events = self._run_stream(
            [
                {"choices": [], "prompt_progress": {"total": 100, "cache": 0, "processed": 40, "time_ms": 5}},
                {"choices": [], "prompt_progress": {"total": 100, "cache": 0, "processed": 100, "time_ms": 9}},
                {"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]},
            ]
        )
        self.assertIs(payload["return_progress"], True)
        progress = [e for e in events if e["type"] == "prompt_progress"]
        self.assertEqual([e["processed"] for e in progress], [40, 100])
        self.assertEqual(progress[0]["total"], 100)
        self.assertIn("model", events[-1]["metrics"])

    def test_tool_call_arguments_stream_as_deltas(self):
        _, events = self._run_stream(
            [
                {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "workspace_write", "arguments": "{\"path\": "}}]}}]},
                {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "\"a.py\"}"}}]}, "finish_reason": "tool_calls"}]},
            ]
        )
        deltas = [e for e in events if e["type"] == "tool_call_delta"]
        self.assertEqual([e["name"] for e in deltas], ["workspace_write", "workspace_write"])
        self.assertEqual(events[-1]["tool_calls"][0]["function"]["arguments"], "{\"path\": \"a.py\"}")

    def test_error_chunk_in_stream_raises_with_server_message(self):
        with self.assertRaisesRegex(RuntimeError, "does not match the expected format"):
            self._run_stream(
                [
                    {"choices": [{"delta": {"content": "partial"}, "finish_reason": None}]},
                    {"error": {"code": 500, "message": "The model produced output that does not match the expected format", "type": "server_error"}},
                ]
            )

    def test_plain_string_error_chunk_raises(self):
        with self.assertRaisesRegex(RuntimeError, "llama-server error: boom"):
            self._run_stream([{"error": "boom"}])


class ContinuationFlowTests(unittest.TestCase):
    def setUp(self):
        self._tmp_dir = tempfile.TemporaryDirectory()
        tmp_path = Path(self._tmp_dir.name)
        self._orig = (db.DB_PATH, db.DATA_DIR, db.WORKSPACE_DIR)
        db.DATA_DIR = tmp_path
        db.WORKSPACE_DIR = tmp_path / "workspace"
        db.DB_PATH = tmp_path / "test_harness.db"
        asyncio.run(db.init_db())
        self.conv = asyncio.run(db.create_conversation(title="Big task", preset="thinking"))
        self.client = TestClient(app, base_url="http://127.0.0.1")

    def tearDown(self):
        db.DB_PATH, db.DATA_DIR, db.WORKSPACE_DIR = self._orig
        self._tmp_dir.cleanup()

    def _post(self, path: str, body: dict, fake: FakeLlama) -> list[tuple[str, dict]]:
        with mock.patch.object(agent, "stream_chat_completion", fake), mock.patch.object(
            agent, "execute_tool", mock.AsyncMock(return_value="TOOL RESULT")
        ):
            res = self.client.post(path, json=body)
        self.assertEqual(res.status_code, 200, res.text)
        return _parse_sse(res.text)

    def _chat(self, fake: FakeLlama, message: str = "Write the whole module") -> list[tuple[str, dict]]:
        return self._post(f"/api/conversations/{self.conv['id']}/chat", {"message": message}, fake)

    def _continue(self, msg_id: str, fake: FakeLlama) -> list[tuple[str, dict]]:
        return self._post(f"/api/conversations/{self.conv['id']}/messages/{msg_id}/continue", {}, fake)

    def _messages(self) -> list[dict]:
        return asyncio.run(db.get_conversation(self.conv["id"]))["messages"]

    def test_truncated_thinking_resumes_in_place(self):
        fake = FakeLlama([{"thinking_deltas": ["Plan:\n1. parse", " input\n2. "], "finish_reason": "length"}])
        events = self._chat(fake)
        done = dict(events)["done"]
        self.assertTrue(done["truncated"])
        msgs = self._messages()
        self.assertEqual(len(msgs), 2)
        self.assertTrue(msgs[-1]["truncated"])
        self.assertNotIn("continuation", msgs[-1])

        fake2 = FakeLlama([{"thinking_deltas": ["validate output\n"], "content_deltas": ["Done."]}])
        events = self._continue(done["message_id"], fake2)
        self.assertFalse(dict(events)["done"]["truncated"])

        call = fake2.calls[0]
        self.assertTrue(call["continue_final_message"])
        sent = call["messages"]
        self.assertEqual(sent[-2], {"role": "user", "content": "Write the whole module"})
        self.assertEqual(
            sent[-1],
            {"role": "assistant", "content": "", "reasoning_content": "Plan:\n1. parse input\n2. "},
        )

        msgs = self._messages()
        self.assertEqual(len(msgs), 2)
        final = msgs[-1]
        self.assertEqual(final["id"], done["message_id"])
        self.assertFalse(final["truncated"])
        self.assertEqual(final["thinking"], "Plan:\n1. parse input\n2. validate output")
        self.assertEqual(final["content"], "Done.")

    def test_truncated_content_after_tool_step_keeps_tool_history(self):
        tool_call = {
            "id": "call_1",
            "type": "function",
            "function": {"name": "run_python", "arguments": "{\"code\": \"print(1)\"}"},
        }
        fake = FakeLlama(
            [
                {"thinking_deltas": ["need to run code"], "tool_calls": [tool_call], "finish_reason": "tool_calls"},
                {"thinking_deltas": ["got 1"], "content_deltas": ["The answer is"], "finish_reason": "length"},
            ]
        )
        done = dict(self._chat(fake))["done"]
        self.assertTrue(done["truncated"])

        fake2 = FakeLlama([{"content_deltas": [" one."]}])
        self._continue(done["message_id"], fake2)
        sent = fake2.calls[0]["messages"]
        self.assertEqual(sent[-4]["role"], "user")
        self.assertEqual(sent[-3]["tool_calls"], [tool_call])
        self.assertEqual(sent[-2], {"role": "tool", "tool_call_id": "call_1", "content": "TOOL RESULT"})
        self.assertEqual(
            sent[-1],
            {"role": "assistant", "content": "The answer is", "reasoning_content": "got 1"},
        )

        final = self._messages()[-1]
        self.assertEqual(final["content"], "The answer is one.")
        self.assertEqual(final["thinking"], "need to run code\n\n---\n\ngot 1")
        self.assertEqual(len(final["tool_events"]), 1)
        self.assertFalse(final["truncated"])

    def test_tool_call_cut_off_by_length_is_not_run_and_model_is_told(self):
        cut = {
            "id": "call_big",
            "type": "function",
            "function": {"name": "workspace_write", "arguments": "{\"path\": \"gen.py\", \"content\": \"import os\\nfor"},
        }
        fake = FakeLlama(
            [{"thinking_deltas": ["write it"], "content_deltas": ["Writing gen.py:"], "tool_calls": [cut], "finish_reason": "length"}]
        )
        with mock.patch.object(agent, "stream_chat_completion", fake), mock.patch.object(
            agent, "execute_tool", mock.AsyncMock(return_value="TOOL RESULT")
        ) as tool:
            res = self.client.post(f"/api/conversations/{self.conv['id']}/chat", json={"message": "go"})
        events = _parse_sse(res.text)
        tool.assert_not_called()
        done = dict(events)["done"]
        self.assertTrue(done["truncated"])
        self.assertEqual(done["stop_reason"], "length")
        self.assertEqual(dict(events)["tool_result"]["result"], agent.TOOL_CALL_CUT_OFF)

        msg = self._messages()[-1]
        self.assertEqual(msg["tool_events"][0]["arguments"], {})
        self.assertEqual(msg["tool_events"][0]["note"], "Writing gen.py:")
        self.assertEqual(msg["content"], "")

        fake2 = FakeLlama([{"content_deltas": ["Splitting it up."]}])
        self._continue(done["message_id"], fake2)
        sent = fake2.calls[0]["messages"]
        self.assertFalse(fake2.calls[0]["continue_final_message"])
        self.assertEqual(sent[-2]["tool_calls"][0]["function"], {"name": "workspace_write", "arguments": "{}"})
        self.assertEqual(sent[-1], {"role": "tool", "tool_call_id": "call_big", "content": agent.TOOL_CALL_CUT_OFF})
        final = self._messages()[-1]
        self.assertEqual(final["content"], "Splitting it up.")
        self.assertFalse(final["truncated"])

    def test_invalid_tool_arguments_are_not_run(self):
        bad = {"id": "call_bad", "type": "function", "function": {"name": "run_python", "arguments": "{\"code\": \"pri"}}
        fake = FakeLlama(
            [
                {"tool_calls": [bad], "finish_reason": "tool_calls"},
                {"content_deltas": ["ok"]},
            ]
        )
        with mock.patch.object(agent, "stream_chat_completion", fake), mock.patch.object(
            agent, "execute_tool", mock.AsyncMock(return_value="TOOL RESULT")
        ) as tool:
            res = self.client.post(f"/api/conversations/{self.conv['id']}/chat", json={"message": "go"})
        tool.assert_not_called()
        self.assertEqual(dict(_parse_sse(res.text))["tool_result"]["result"], agent.TOOL_ARGS_INVALID)

    def test_continue_can_be_truncated_again(self):
        fake = FakeLlama([{"thinking_deltas": ["a "], "finish_reason": "length"}])
        msg_id = dict(self._chat(fake))["done"]["message_id"]
        fake2 = FakeLlama([{"thinking_deltas": ["b "], "finish_reason": "length"}])
        self.assertTrue(dict(self._continue(msg_id, fake2))["done"]["truncated"])
        fake3 = FakeLlama([{"thinking_deltas": ["c"], "content_deltas": ["ok"]}])
        self._continue(msg_id, fake3)
        self.assertEqual(fake3.calls[0]["messages"][-1]["reasoning_content"], "a b ")
        self.assertEqual(self._messages()[-1]["thinking"], "a b c")

    def test_continue_rejects_finished_or_older_messages(self):
        fake = FakeLlama([{"content_deltas": ["complete"]}])
        msg_id = dict(self._chat(fake))["done"]["message_id"]
        res = self.client.post(f"/api/conversations/{self.conv['id']}/messages/{msg_id}/continue", json={})
        self.assertEqual(res.status_code, 409)

        fake = FakeLlama([{"thinking_deltas": ["x"], "finish_reason": "length"}, {"content_deltas": ["y"]}])
        old_id = dict(self._chat(fake))["done"]["message_id"]
        self._chat(fake, "something else")
        res = self.client.post(f"/api/conversations/{self.conv['id']}/messages/{old_id}/continue", json={})
        self.assertEqual(res.status_code, 409)

    def test_presets_default_to_no_output_limit(self):
        fake = FakeLlama([{"content_deltas": ["hi"]}])
        self._chat(fake)
        self.assertEqual(fake.calls[0]["max_tokens"], 0)
        self.assertTrue(all(p["max_tokens"] == 0 for p in PRESETS.values()))

    def test_max_tool_steps_pauses_cleanly_without_dropping_tools_and_resumes(self):
        tc1 = {"id": "call_1", "type": "function", "function": {"name": "run_python", "arguments": "{\"code\": \"print(1)\"}"}}
        tc2 = {"id": "call_2", "type": "function", "function": {"name": "run_python", "arguments": "{\"code\": \"print(2)\"}"}}
        tc3 = {"id": "call_3", "type": "function", "function": {"name": "run_python", "arguments": "{\"code\": \"print(3)\"}"}}
        fake = FakeLlama(
            [
                {"thinking_deltas": ["step 1"], "tool_calls": [tc1], "finish_reason": "tool_calls"},
                {"thinking_deltas": ["step 2"], "tool_calls": [tc2], "finish_reason": "tool_calls"},
            ]
        )
        events = self._post(
            f"/api/conversations/{self.conv['id']}/chat",
            {"message": "Run three steps", "enabled_tools": ["run_python"], "max_tool_steps": 2},
            fake,
        )
        done = dict(events)["done"]
        self.assertEqual(len(fake.calls), 2)
        self.assertTrue(all(c["tools"] for c in fake.calls))
        self.assertTrue(done["truncated"])
        self.assertEqual(done["stop_reason"], "max_tool_steps")

        msgs = self._messages()
        self.assertEqual(len(msgs), 2)
        self.assertTrue(msgs[-1]["truncated"])
        self.assertEqual(msgs[-1]["stop_reason"], "max_tool_steps")
        self.assertEqual(len(msgs[-1]["tool_events"]), 2)

        fake2 = FakeLlama(
            [
                {"thinking_deltas": ["step 3"], "tool_calls": [tc3], "finish_reason": "tool_calls"},
                {"thinking_deltas": ["done"], "content_deltas": ["All three finished."]},
            ]
        )
        events2 = self._post(
            f"/api/conversations/{self.conv['id']}/messages/{done['message_id']}/continue",
            {"enabled_tools": ["run_python"], "max_tool_steps": 2},
            fake2,
        )
        done2 = dict(events2)["done"]
        self.assertFalse(done2["truncated"])
        self.assertIsNone(done2["stop_reason"])
        self.assertFalse(fake2.calls[0]["continue_final_message"])
        self.assertTrue(all(c["tools"] for c in fake2.calls))

        sent = fake2.calls[0]["messages"]
        self.assertEqual(sent[-4]["tool_calls"], [tc1])
        self.assertEqual(sent[-3], {"role": "tool", "tool_call_id": "call_1", "content": "TOOL RESULT"})
        self.assertEqual(sent[-2]["tool_calls"], [tc2])
        self.assertEqual(sent[-1], {"role": "tool", "tool_call_id": "call_2", "content": "TOOL RESULT"})

        final = self._messages()[-1]
        self.assertEqual(final["id"], done["message_id"])
        self.assertEqual(final["content"], "All three finished.")
        self.assertEqual(len(final["tool_events"]), 3)
        self.assertFalse(final["truncated"])
        self.assertIsNone(final["stop_reason"])

    def test_model_is_not_told_about_the_tool_step_limit(self):
        tc1 = {"id": "call_1", "type": "function", "function": {"name": "run_python", "arguments": "{\"code\": \"print(1)\"}"}}
        tc2 = {"id": "call_2", "type": "function", "function": {"name": "run_python", "arguments": "{\"code\": \"print(2)\"}"}}
        fake = FakeLlama(
            [
                {"tool_calls": [tc1], "finish_reason": "tool_calls"},
                {"tool_calls": [tc2], "finish_reason": "tool_calls"},
            ]
        )
        events = self._post(
            f"/api/conversations/{self.conv['id']}/chat",
            {"message": "Run two steps", "enabled_tools": ["run_python"], "max_tool_steps": 2},
            fake,
        )
        statuses = [d for name, d in events if name == "status" and "limit" in d]
        self.assertEqual({d["limit"] for d in statuses}, {2})
        sent = fake.calls[1]["messages"]
        self.assertEqual(sent[-1]["content"], "TOOL RESULT")
        self.assertFalse(any("tool step" in str(m.get("content") or "").lower() for m in sent))
        self.assertEqual(self._messages()[-1]["tool_events"][0]["result"], "TOOL RESULT")

    def test_text_before_a_tool_call_is_kept_as_a_tool_note_not_the_answer(self):
        tc1 = {"id": "call_1", "type": "function", "function": {"name": "run_python", "arguments": "{}"}}
        fake = FakeLlama(
            [
                {"content_deltas": ["Let me run it."], "tool_calls": [tc1], "finish_reason": "tool_calls"},
                {"content_deltas": ["It printed 1."]},
            ]
        )
        events = self._post(
            f"/api/conversations/{self.conv['id']}/chat",
            {"message": "Run it", "enabled_tools": ["run_python"]},
            fake,
        )
        self.assertEqual(dict(events)["tool_call"]["note"], "Let me run it.")
        msg = self._messages()[-1]
        self.assertEqual(msg["content"], "It printed 1.")
        self.assertEqual(msg["tool_events"][0]["note"], "Let me run it.")
        self.assertEqual(fake.calls[1]["messages"][-2]["content"], "Let me run it.")

    def test_reply_saves_steps_in_order_and_run_totals(self):
        tc1 = {"id": "call_1", "type": "function", "function": {"name": "run_python", "arguments": "{}"}}
        fake = FakeLlama(
            [
                {"thinking_deltas": ["plan"], "content_deltas": ["Running it."], "tool_calls": [tc1], "finish_reason": "tool_calls"},
                {"thinking_deltas": ["check"], "content_deltas": ["Done."]},
            ]
        )
        events = self._post(
            f"/api/conversations/{self.conv['id']}/chat",
            {"message": "Run it", "enabled_tools": ["run_python"]},
            fake,
        )
        self.assertNotIn("steps", dict(events)["done"]["metrics"])
        m = self._messages()[-1]["metrics"]
        self.assertEqual(
            [(st["thinking"], st["note"], st["tools"]) for st in m["steps"]],
            [("plan", "Running it.", ["call_1"]), ("check", "", [])],
        )
        self.assertEqual(m["run"]["tokens"], 20)


class MigrationTests(unittest.TestCase):
    def test_init_db_adds_continuation_column_to_old_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            path = tmp_path / "old.db"
            con = sqlite3.connect(path)
            con.execute(
                """
                CREATE TABLE messages (
                    id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, role TEXT NOT NULL,
                    content TEXT NOT NULL DEFAULT '', thinking TEXT NOT NULL DEFAULT '',
                    tool_events_json TEXT NOT NULL DEFAULT '[]', metrics_json TEXT NOT NULL DEFAULT '{}',
                    attachments_json TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL
                )
                """
            )
            con.commit()
            con.close()
            orig = (db.DB_PATH, db.DATA_DIR, db.WORKSPACE_DIR)
            db.DB_PATH, db.DATA_DIR, db.WORKSPACE_DIR = path, tmp_path, tmp_path / "ws"
            try:
                asyncio.run(db.init_db())
            finally:
                db.DB_PATH, db.DATA_DIR, db.WORKSPACE_DIR = orig
            con = sqlite3.connect(path)
            cols = {row[1] for row in con.execute("PRAGMA table_info(messages)")}
            con.close()
            self.assertIn("continuation_json", cols)


if __name__ == "__main__":
    unittest.main()
