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

from app import activity, agent, chat_titles, database as db, llm_client
from app.main import app
from app.routes import chats


class CleanTitleTests(unittest.TestCase):
    def test_strips_quotes_prefix_markdown_and_punctuation(self):
        self.assertEqual(chat_titles.clean_title('"Fixing CUDA OOM errors."'), "Fixing CUDA OOM errors")
        self.assertEqual(chat_titles.clean_title("Title: Rust lifetimes explained"), "Rust lifetimes explained")
        self.assertEqual(chat_titles.clean_title("**Title:** Docker setup"), "Docker setup")
        self.assertEqual(chat_titles.clean_title("# Sourdough  starter\nextra line"), "Sourdough starter")

    def test_drops_think_blocks_and_empty_output(self):
        self.assertEqual(chat_titles.clean_title("<think>hmm</think>\nPython benchmarks"), "Python benchmarks")
        self.assertEqual(chat_titles.clean_title("<think>never closed"), "")
        self.assertEqual(chat_titles.clean_title("   \n "), "")

    def test_caps_length_on_word_boundary(self):
        title = chat_titles.clean_title("word " * 30)
        self.assertLessEqual(len(title), chat_titles.TITLE_MAX_CHARS)
        self.assertFalse(title.endswith(" "))
        self.assertTrue(all(w == "word" for w in title.split()))


class FirstExchangeTests(unittest.TestCase):
    def test_picks_first_user_and_following_assistant(self):
        msgs = [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi there"},
            {"role": "user", "content": "second"},
        ]
        self.assertEqual(chat_titles.first_exchange(msgs), ("hello", "hi there"))

    def test_needs_an_assistant_reply(self):
        self.assertIsNone(chat_titles.first_exchange([{"role": "user", "content": "hello"}]))

    def test_attachment_only_message_uses_file_names(self):
        msgs = [
            {"role": "user", "content": "", "attachments": [{"name": "log.txt", "content": "x"}]},
            {"role": "assistant", "content": "ok"},
        ]
        self.assertEqual(chat_titles.first_exchange(msgs), ("[Attached: log.txt]", "ok"))

    def test_prompt_clips_long_text(self):
        msgs = chat_titles.build_title_messages("a" * 10000, "b" * 10000)
        self.assertLess(len(msgs[1]["content"]), 4000)


class TitleRequestPayloadTests(unittest.TestCase):
    def test_generate_title_is_small_non_streaming_and_without_thinking(self):
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["payload"] = json.loads(request.content)
            return httpx.Response(200, json={"choices": [{"message": {"content": "Local LLM setup."}}]})

        real_client = httpx.AsyncClient

        def client_factory(*args, **kw):
            kw["transport"] = httpx.MockTransport(handler)
            return real_client(*args, **kw)

        with mock.patch.object(llm_client.httpx, "AsyncClient", side_effect=client_factory):
            title = asyncio.run(chat_titles.generate_title("how do I run llama.cpp", "Use docker"))

        payload = captured["payload"]
        self.assertEqual(title, "Local LLM setup")
        self.assertIs(payload["stream"], False)
        self.assertEqual(payload["max_tokens"], chat_titles.TITLE_MAX_TOKENS)
        self.assertIs(payload["chat_template_kwargs"]["enable_thinking"], False)
        self.assertNotIn("tools", payload)


class _DbCase(unittest.TestCase):
    def setUp(self):
        self._tmp_dir = tempfile.TemporaryDirectory()
        tmp_path = Path(self._tmp_dir.name)
        self._orig = (db.DB_PATH, db.DATA_DIR, db.WORKSPACE_DIR)
        db.DATA_DIR = tmp_path
        db.WORKSPACE_DIR = tmp_path / "workspace"
        db.DB_PATH = tmp_path / "test_harness.db"

    def tearDown(self):
        db.DB_PATH, db.DATA_DIR, db.WORKSPACE_DIR = self._orig
        self._tmp_dir.cleanup()


class TitleStateMigrationTests(_DbCase):
    def test_existing_rows_keep_custom_titles_and_placeholders_become_pending(self):
        con = sqlite3.connect(db.DB_PATH)
        con.execute(
            "CREATE TABLE conversations (id TEXT PRIMARY KEY, title TEXT NOT NULL, preset TEXT NOT NULL "
            "DEFAULT 'thinking', system_prompt TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, "
            "updated_at TEXT NOT NULL)"
        )
        con.executemany(
            "INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?, ?, 'now', 'now')",
            [("a", "New chat"), ("b", "New Chat"), ("c", "My project notes")],
        )
        con.commit()
        con.close()

        asyncio.run(db.init_db())
        asyncio.run(db.init_db())
        states = {c["id"]: c["title_state"] for c in asyncio.run(db.list_conversations())}
        self.assertEqual(states, {"a": "pending", "b": "pending", "c": "manual"})


class AutoTitleFlowTests(_DbCase):
    def setUp(self):
        super().setUp()
        asyncio.run(db.init_db())
        self.client = TestClient(app, base_url="http://127.0.0.1")

    def _conv_with_exchange(self, title="New chat"):
        conv = asyncio.run(db.create_conversation(title=title))
        asyncio.run(db.add_message(conv["id"], "user", "How do I bake sourdough bread?"))
        asyncio.run(db.add_message(conv["id"], "assistant", "Start with an active starter..."))
        return conv

    def _auto_title(self, conv_id, gen):
        with mock.patch.object(chats, "generate_title", gen):
            res = self.client.post(f"/api/conversations/{conv_id}/auto-title")
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def test_create_sets_state_from_title(self):
        self.assertEqual(asyncio.run(db.create_conversation(title="New chat"))["title_state"], "pending")
        self.assertEqual(asyncio.run(db.create_conversation(title="Taxes 2026"))["title_state"], "manual")

    def test_generates_and_saves_title_once(self):
        conv = self._conv_with_exchange()
        gen = mock.AsyncMock(return_value="Baking sourdough bread")
        data = self._auto_title(conv["id"], gen)
        self.assertEqual(data, {"title": "Baking sourdough bread", "title_state": "auto", "generated": True})
        gen.assert_awaited_once_with("How do I bake sourdough bread?", "Start with an active starter...")
        saved = asyncio.run(db.get_conversation(conv["id"]))
        self.assertEqual((saved["title"], saved["title_state"]), ("Baking sourdough bread", "auto"))

        again = mock.AsyncMock(return_value="Other")
        self.assertFalse(self._auto_title(conv["id"], again)["generated"])
        again.assert_not_awaited()

    def test_never_touches_a_manual_title(self):
        conv = self._conv_with_exchange(title="Bread")
        gen = mock.AsyncMock(return_value="Baking sourdough bread")
        data = self._auto_title(conv["id"], gen)
        self.assertEqual((data["title"], data["generated"]), ("Bread", False))
        gen.assert_not_awaited()

    def test_rename_marks_title_manual(self):
        conv = self._conv_with_exchange()
        res = self.client.patch(f"/api/conversations/{conv['id']}", json={"title": "Mine"})
        self.assertEqual(res.json()["title_state"], "manual")
        res = self.client.patch(f"/api/conversations/{conv['id']}", json={"preset": "thinking"})
        self.assertEqual(res.json()["title_state"], "manual")

    def test_rename_during_generation_wins(self):
        conv = self._conv_with_exchange()

        async def slow_gen(*_args):
            await db.update_conversation(conv["id"], title="User picked", title_state="manual")
            return "Model picked"

        data = self._auto_title(conv["id"], slow_gen)
        self.assertEqual((data["title"], data["title_state"], data["generated"]), ("User picked", "manual", False))

    def test_failure_keeps_pending_for_a_later_retry(self):
        conv = self._conv_with_exchange()
        data = self._auto_title(conv["id"], mock.AsyncMock(side_effect=RuntimeError("llama-server is unreachable")))
        self.assertFalse(data["generated"])
        self.assertIn("unreachable", data["error"])
        self.assertEqual(asyncio.run(db.get_conversation(conv["id"]))["title_state"], "pending")

        data = self._auto_title(conv["id"], mock.AsyncMock(return_value=""))
        self.assertFalse(data["generated"])
        self.assertEqual(asyncio.run(db.get_conversation(conv["id"]))["title_state"], "pending")

    def test_skips_while_a_reply_is_streaming(self):
        conv = self._conv_with_exchange()
        gen = mock.AsyncMock(return_value="x")
        with mock.patch.object(activity, "_running_chats", 1):
            self.assertFalse(self._auto_title(conv["id"], gen)["generated"])
        gen.assert_not_awaited()

    def test_needs_a_finished_exchange(self):
        conv = asyncio.run(db.create_conversation(title="New chat"))
        asyncio.run(db.add_message(conv["id"], "user", "hi"))
        gen = mock.AsyncMock(return_value="x")
        self.assertFalse(self._auto_title(conv["id"], gen)["generated"])
        gen.assert_not_awaited()

    def test_unknown_conversation_is_404(self):
        self.assertEqual(self.client.post("/api/conversations/nope/auto-title").status_code, 404)

    def test_first_message_gives_a_placeholder_title_until_the_model_names_it(self):
        conv = asyncio.run(db.create_conversation(title="New chat"))

        async def fake_stream(messages, **kwargs):
            yield {
                "type": "completion_end", "content": "ok", "thinking": "", "raw_content": "ok",
                "raw_thinking": "", "finish_reason": "stop", "tool_calls": [], "metrics": {},
            }

        with mock.patch.object(agent, "stream_chat_completion", fake_stream):
            res = self.client.post(
                f"/api/conversations/{conv['id']}/chat",
                json={"message": "Explain   rust lifetimes", "preset": "thinking"},
            )
        self.assertEqual(res.status_code, 200, res.text)
        saved = asyncio.run(db.get_conversation(conv["id"]))
        self.assertEqual((saved["title"], saved["title_state"]), ("Explain rust lifetimes", "pending"))


if __name__ == "__main__":
    unittest.main()
