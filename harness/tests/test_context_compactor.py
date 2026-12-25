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

from fastapi.testclient import TestClient

from app import context_compactor, database as db, history, llm_client
from app.main import app


class _TempDbMixin:
    def setUp(self):
        super().setUp()
        self._tmp_dir = tempfile.TemporaryDirectory()
        tmp_path = Path(self._tmp_dir.name)
        self._orig_db_path = db.DB_PATH
        self._orig_data_dir = db.DATA_DIR
        self._orig_ws_dir = db.WORKSPACE_DIR
        db.DATA_DIR = tmp_path
        db.WORKSPACE_DIR = tmp_path / "workspace"
        db.DB_PATH = tmp_path / "test_harness.db"
        asyncio.run(db.init_db())

    def tearDown(self):
        db.DB_PATH = self._orig_db_path
        db.DATA_DIR = self._orig_data_dir
        db.WORKSPACE_DIR = self._orig_ws_dir
        self._tmp_dir.cleanup()
        super().tearDown()


class DatabaseCompactionTests(_TempDbMixin, unittest.TestCase):
    def test_save_chain_and_undo_compaction_non_destructive(self):
        async def _run():
            conv = await db.create_conversation(title="Compaction Test", preset="coding")
            cid = conv["id"]
            m1 = await db.add_message(cid, "user", "First question")
            m2 = await db.add_message(cid, "assistant", "First answer")
            m3 = await db.add_message(cid, "user", "Follow up")
            m4 = await db.add_message(cid, "assistant", "Follow up answer")

            c1 = await db.save_compaction(
                cid,
                summary_markdown="### Preserved Intent\n#### Setup\nFirst phase",
                sections=[{"id": "t1", "title": "Setup", "level": "preserve_intent", "content": "First phase"}],
                discarded=[],
                covered_message_ids=[m1["id"], m2["id"]],
                tokens_before=200,
                tokens_after=40,
            )
            self.assertTrue(c1["active"])
            self.assertEqual(c1["covered_message_ids"], [m1["id"], m2["id"]])

            # Chained compaction passes only newly active m3, must union with [m1, m2]
            c2 = await db.save_compaction(
                cid,
                summary_markdown="### Standard Summary\n#### Combined\nPhases 1 & 2",
                sections=[{"id": "t2", "title": "Combined", "level": "standard", "content": "Phases 1 & 2"}],
                discarded=[{"id": "d1", "title": "Small talk"}],
                covered_message_ids=[m3["id"]],
                tokens_before=300,
                tokens_after=55,
            )
            self.assertEqual(c2["covered_message_ids"], [m1["id"], m2["id"], m3["id"]])

            loaded = await db.get_conversation(cid)
            self.assertIsNotNone(loaded)
            # Non-destructive: all 4 original messages remain in DB
            self.assertEqual([m["id"] for m in loaded["messages"]], [m1["id"], m2["id"], m3["id"], m4["id"]])
            self.assertEqual(loaded["active_compaction"]["id"], c2["id"])

            # Undo c2 -> restores c1 as active
            restored = await db.undo_active_compaction(cid)
            self.assertIsNotNone(restored)
            self.assertEqual(restored["id"], c1["id"])
            self.assertEqual(restored["covered_message_ids"], [m1["id"], m2["id"]])

            # Undo c1 -> no active compaction left, all 4 messages intact
            restored2 = await db.undo_active_compaction(cid)
            self.assertIsNone(restored2)
            final_conv = await db.get_conversation(cid)
            self.assertIsNone(final_conv["active_compaction"])
            self.assertEqual(len(final_conv["messages"]), 4)

            # Extra undo is a safe no-op
            self.assertIsNone(await db.undo_active_compaction(cid))

        asyncio.run(_run())


class BuildLlmMessagesTests(unittest.TestCase):
    def test_build_llm_messages_injects_memory_and_skips_covered(self):
        conv = {
            "active_compaction": {
                "summary_markdown": "### Preserved Intent\nKeep SQLite WAL enabled.",
                "covered_message_ids": ["m1", "m2"],
            },
            "messages": [
                {"id": "m1", "role": "user", "content": "Old question", "attachments": []},
                {"id": "m2", "role": "assistant", "content": "Old reply", "attachments": []},
                {
                    "id": "m3",
                    "role": "user",
                    "content": "Recent question",
                    "attachments": [{"name": "spec.txt", "content": "hello world"}],
                },
                {"id": "m4", "role": "assistant", "content": "Recent reply", "attachments": []},
            ],
        }
        conv["messages"].append(
            {
                "id": "m5",
                "role": "user",
                "content": "Current prompt",
                "attachments": [{"name": "notes.md", "content": "extra note"}],
            }
        )
        msgs = history.build_history(conv, "You are a helpful local assistant.")
        self.assertEqual([m["role"] for m in msgs], ["system", "user", "assistant", "user"])
        self.assertTrue(msgs[0]["content"].startswith("You are a helpful local assistant.\n\n[Compacted Conversation Memory]\n"))
        self.assertIn("Keep SQLite WAL enabled.", msgs[0]["content"])

        contents = [m["content"] for m in msgs]
        self.assertNotIn("Old question", " ".join(contents))
        self.assertNotIn("Old reply", " ".join(contents))
        self.assertEqual(msgs[1]["role"], "user")
        self.assertIn("[Attached file: spec.txt]", msgs[1]["content"])
        self.assertEqual(msgs[2], {"role": "assistant", "content": "Recent reply"})
        self.assertEqual(msgs[3]["role"], "user")
        self.assertIn("[Attached file: notes.md]", msgs[3]["content"])
        self.assertIn("Current prompt", msgs[3]["content"])

    def test_build_llm_messages_all_discard_empty_summary_still_skips_covered(self):
        conv = {
            "active_compaction": {
                "summary_markdown": "",
                "covered_message_ids": ["m1"],
            },
            "messages": [
                {"id": "m1", "role": "user", "content": "Discarded turn", "attachments": []},
                {"id": "m2", "role": "assistant", "content": "Kept turn", "attachments": []},
            ],
        }
        conv["messages"].append({"id": "m3", "role": "user", "content": "Next", "attachments": []})
        msgs = history.build_history(conv, "Sys")
        self.assertEqual([m["role"] for m in msgs], ["system", "assistant", "user"])
        self.assertEqual(msgs[1]["content"], "Kept turn")


class TokenizationAndBreakdownTests(unittest.TestCase):
    def test_tokenize_texts_fallback_and_online(self):
        async def _offline_post(*_args, **_kwargs):
            raise httpx.ConnectError("connection refused")

        with mock.patch("app.llm_client.httpx.AsyncClient") as mock_cls:
            client_inst = mock_cls.return_value.__aenter__.return_value
            client_inst.post = mock.AsyncMock(side_effect=_offline_post)
            counts, exact = asyncio.run(llm_client.tokenize_texts(["", "a", "hello world!"]))

        self.assertFalse(exact)
        self.assertEqual(counts[0], 0)
        self.assertEqual(counts[1], 1)
        self.assertEqual(counts[2], max(1, round(len("hello world!") / 3.8)))

        class _FakeResp:
            status_code = 200

            def json(self):
                return {"tokens": [10, 20, 30, 40]}

        with mock.patch("app.llm_client.httpx.AsyncClient") as mock_cls:
            client_inst = mock_cls.return_value.__aenter__.return_value
            client_inst.post = mock.AsyncMock(return_value=_FakeResp())
            counts2, exact2 = asyncio.run(llm_client.tokenize_texts(["", "four tokens here"]))

        self.assertTrue(exact2)
        self.assertEqual(counts2, [0, 4])

    def test_compute_context_usage_breakdown_math(self):
        conv = {
            "system_prompt": "Be concise.",
            "active_compaction": {
                "summary_markdown": "Remember port 8080.",
                "covered_message_ids": ["m0"],
                "created_at": "2026-01-01T00:00:00Z",
            },
            "messages": [
                {"id": "m0", "role": "user", "content": "Already compacted", "attachments": []},
                {
                    "id": "m1",
                    "role": "user",
                    "content": "Active user msg",
                    "attachments": [{"name": "a.py", "content": "print(1)"}],
                    "created_at": "2026-01-01T00:01:00Z",
                },
                {
                    "id": "m2",
                    "role": "assistant",
                    "content": "Active assistant msg",
                    "attachments": [],
                    "created_at": "2026-01-01T00:02:00Z",
                },
            ],
        }

        async def _fake_status():
            return {"state": "ready", "n_ctx": 16384}

        async def _fake_tok(texts):
            return [llm_client.estimate_token_count(t) for t in texts], False

        with (
            mock.patch.object(context_compactor, "get_llama_status", side_effect=_fake_status),
            mock.patch.object(context_compactor, "tokenize_texts", side_effect=_fake_tok),
        ):
            usage = asyncio.run(
                context_compactor.compute_context_usage(
                    conv,
                    tool_schemas=[{"type": "function", "function": {"name": "get_datetime"}}],
                    draft_text="Drafting reply",
                    draft_attachments=[{"name": "d.txt", "content": "draft att"}],
                )
            )

        self.assertEqual(usage["n_ctx"], 16384)
        self.assertFalse(usage["exact"])
        bd = usage["breakdown"]
        self.assertEqual(set(bd.keys()), {"system_prompt", "tool_schemas", "compacted_memory", "messages", "attachments", "draft"})
        self.assertEqual(usage["used_tokens"], sum(bd.values()))
        self.assertEqual(usage["percent"], round((usage["used_tokens"] / 16384) * 100, 1))
        self.assertEqual(usage["active_message_count"], 2)
        self.assertEqual([t["turn_index"] for t in usage["active_turns"]], [0, 1, 2])
        self.assertEqual(usage["active_turns"][0]["role"], "memory")
        self.assertEqual(usage["active_turns"][1]["attachments"][0]["name"], "a.py")


class TranscriptTests(unittest.TestCase):
    def _conv(self, result, attachment="def f(): pass"):
        event = {"id": "c1", "name": "fetch_url", "arguments": {"url": "http://x"}, "result": result}
        steps = [{"thinking": "secret plan", "note": "Looking it up", "tools": ["c1"]}, {"thinking": "", "note": "", "tools": []}]
        return {
            "messages": [
                {"id": "m1", "role": "user", "content": "Check the port", "attachments": [{"name": "a.py", "content": attachment}]},
                {"id": "m2", "role": "assistant", "content": "It is open.", "tool_events": [event], "metrics": {"steps": steps}},
            ]
        }

    TURNS = [
        {"turn_index": 1, "message_id": "m1", "role": "user", "content": "Check the port", "tokens": 9, "attachments": [{"name": "a.py", "tokens": 5, "preview": "def"}]},
        {"turn_index": 2, "message_id": "m2", "role": "assistant", "content": "It is open.", "tokens": 9, "attachments": []},
    ]

    def _fit(self, conv, budget, tok=lambda t: len(t) // 4, **kwargs):
        fake = mock.AsyncMock(side_effect=lambda texts: ([tok(t) for t in texts], True))
        with mock.patch.object(context_compactor, "tokenize_texts", fake):
            return asyncio.run(context_compactor._fit_transcript(self.TURNS, budget, conv, **kwargs))

    def test_tool_work_is_part_of_the_transcript(self):
        text = self._fit(self._conv("port 8471 is open"), 4000)
        for part in ("Check the port", "def f(): pass", "Looking it up", "fetch_url", "http://x", "port 8471 is open", "It is open."):
            self.assertIn(part, text)
        self.assertNotIn("secret plan", text)

    def test_long_attachments_are_whole_when_they_fit(self):
        text = self._fit(self._conv("ok", "x" * 30000 + "END"), 20000)
        self.assertIn("x" * 30000 + "END", text)

    def test_big_tool_results_never_push_out_the_messages(self):
        text = self._fit(self._conv("A" * 90000 + "TAIL"), 1000)
        self.assertLessEqual(len(text), 3200)
        for part in ("Check the port", "Looking it up", "It is open.", "trimmed for context budget", "TAIL"):
            self.assertIn(part, text)

    def test_dense_text_is_cut_until_it_fits(self):
        text = self._fit(self._conv("7" * 90000), 1000, tok=len)
        self.assertLessEqual(len(text), 1000)

    def test_topic_pass_clips_details(self):
        text = self._fit(self._conv("A" * 9000), 20000, detail_chars=500)
        self.assertLess(text.count("A"), 520)


class TwoPassCompactorTests(unittest.TestCase):
    def _sample_usage(self):
        return {
            "n_ctx": 32768,
            "used_tokens": 500,
            "exact": True,
            "active_turns": [
                {"turn_index": 1, "message_id": "m1", "role": "user", "content": "Build auth API", "tokens": 100, "attachments": []},
                {"turn_index": 2, "message_id": "m2", "role": "assistant", "content": "Off-topic joke", "tokens": 50, "attachments": []},
                {"turn_index": 3, "message_id": "m3", "role": "user", "content": "Add JWT + fix typo", "tokens": 120, "attachments": []},
                {"turn_index": 4, "message_id": "m4", "role": "assistant", "content": "Unmentioned turn", "tokens": 80, "attachments": []},
                {"turn_index": 5, "message_id": "m5", "role": "user", "content": "Confirm token TTL 15m", "tokens": 90, "attachments": []},
            ],
        }

    def test_pass1_non_contiguous_shared_and_uncategorized_catchall(self):
        usage = self._sample_usage()
        fake_llm_output = (
            "<think>internal planning</think>\n"
            "```json\n"
            + json.dumps(
                {
                    "threads": [
                        {
                            "id": "t1",
                            "title": "Auth & JWT Design",
                            "gist": "JWT spec and TTL 15m",
                            "turn_indices": [1, 3, 5],
                            "recommended_level": "preserve_intent",
                            "reason": "Core requirement",
                        },
                        {
                            "id": "t2",
                            "title": "Side Tangent",
                            "gist": "Joke and typo",
                            "turn_indices": [2, 3],
                            "recommended_level": "discard",
                            "reason": "Noise",
                        },
                    ],
                    "questions": [
                        {"id": "q1", "question": "Keep refresh token spec?"},
                        {"id": "q2", "question": "Keep CORS origins?"},
                        {"id": "q3", "question": "Should be capped"},
                    ],
                }
            )
            + "\n```"
        )

        with mock.patch.object(context_compactor, "chat_completion_once", new=mock.AsyncMock(return_value=fake_llm_output)):
            res = asyncio.run(context_compactor.analyze_conversation_threads(usage))

        self.assertFalse(res["parse_fallback"])
        self.assertEqual(res["total_turns"], 5)
        self.assertEqual(len(res["questions"]), 2)

        threads_by_title = {t["title"]: t for t in res["threads"]}
        self.assertIn("Uncategorized / Other", threads_by_title)
        uncat = threads_by_title["Uncategorized / Other"]
        self.assertEqual(uncat["turn_indices"], [4])
        self.assertEqual(uncat["recommended_level"], "standard")
        self.assertEqual(uncat["source_tokens"], 80)

        t1 = threads_by_title["Auth & JWT Design"]
        t2 = threads_by_title["Side Tangent"]
        self.assertEqual(t1["turn_indices"], [1, 3, 5])
        self.assertEqual(t1["source_tokens"], 310)
        self.assertEqual(t1["shared_turn_indices"], [3])
        self.assertEqual(t2["shared_turn_indices"], [3])

    def test_pass1_parse_failure_fallback_and_transcript_budget(self):
        huge_text = "X" * 25000
        usage = {
            "n_ctx": 1200,
            "used_tokens": 6000,
            "exact": False,
            "active_turns": [
                {"turn_index": 1, "message_id": "m1", "role": "user", "content": huge_text, "tokens": 6500, "attachments": []},
                {"turn_index": 2, "message_id": "m2", "role": "assistant", "content": "Short reply", "tokens": 5, "attachments": []},
            ],
        }
        captured_prompts = []

        async def _fake_once(messages, **_kwargs):
            captured_prompts.append(messages[1]["content"])
            return "Sorry, I could not emit JSON."

        with mock.patch.object(context_compactor, "chat_completion_once", side_effect=_fake_once):
            res = asyncio.run(context_compactor.analyze_conversation_threads(usage))

        self.assertTrue(res["parse_fallback"])
        self.assertEqual(len(res["threads"]), 1)
        self.assertEqual(res["threads"][0]["turn_indices"], [1, 2])
        # Prompt must stay safely bounded well below huge_text
        self.assertLess(len(captured_prompts[0]), 4000)

    def _preview(self, answer: str, threads: list[dict]) -> dict:
        tokens = mock.AsyncMock(side_effect=lambda texts: ([len(t) for t in texts], True))
        with (
            mock.patch.object(context_compactor, "chat_completion_once", new=mock.AsyncMock(return_value=answer)),
            mock.patch.object(context_compactor, "tokenize_texts", tokens),
        ):
            return asyncio.run(context_compactor.generate_compaction_preview(self._sample_usage(), threads))

    def test_code_blocks_inside_the_answer_are_read(self):
        code = "Run this:\n```python\nprint({'a': 1})\n```\nand keep {braces}."
        threads = [{"id": "t1", "title": "Auth", "gist": "G", "turn_indices": [1, 3], "level": "standard"}]
        answer = json.dumps({"sections": [{"id": "t1", "title": "Auth", "content": code}]})
        for raw in (answer, f"```json\n{answer}\n```", f"The {{format}} is:\n{answer}\nDone."):
            with self.subTest(raw[:12]):
                self.assertEqual([s["content"] for s in self._preview(raw, threads)["sections"]], [code])

    def test_a_topic_the_model_leaves_out_keeps_its_description(self):
        threads = [
            {"id": "t1", "title": "Auth", "gist": "JWT login", "turn_indices": [1, 3], "level": "standard"},
            {"id": "t2", "title": "Tokens", "gist": "TTL is 15 minutes", "turn_indices": [5], "level": "preserve_intent"},
        ]
        sections = self._preview(json.dumps({"sections": [{"id": "t1", "content": "Auth API"}]}), threads)["sections"]
        self.assertEqual([(s["title"], s["content"], s.get("left_out", False)) for s in sections], [("Auth", "Auth API", False), ("Tokens", "TTL is 15 minutes", True)])

    def test_pass2_all_discard_fast_path_makes_zero_llm_calls(self):
        usage = self._sample_usage()
        threads = [
            {"id": "t1", "title": "Topic 1", "gist": "G1", "turn_indices": [1, 2, 3], "level": "discard", "source_tokens": 270},
            {"id": "t2", "title": "Topic 2", "gist": "G2", "turn_indices": [4, 5], "level": "discard", "source_tokens": 170},
        ]
        with mock.patch.object(
            context_compactor,
            "chat_completion_once",
            side_effect=AssertionError("LLM must not be called for all-discard fast path"),
        ):
            preview = asyncio.run(context_compactor.generate_compaction_preview(usage, threads))

        self.assertEqual(preview["sections"], [])
        self.assertEqual(preview["summary_markdown"], "")
        self.assertEqual(preview["tokens_before"], 440)
        self.assertEqual(preview["tokens_after"], 0)
        self.assertEqual(preview["saved_tokens"], 440)
        self.assertEqual(len(preview["discarded"]), 2)
        self.assertEqual(preview["covered_message_ids"], ["m1", "m2", "m3", "m4", "m5"])

    def test_pass2_fidelity_synthesis_drops_discard_only_turns(self):
        usage = self._sample_usage()
        threads = [
            {"id": "t1", "title": "Auth Spec", "gist": "JWT TTL", "turn_indices": [1, 3, 5], "level": "preserve_intent"},
            {"id": "t2", "title": "Off-topic Joke", "gist": "Joke", "turn_indices": [2], "level": "discard"},
            {"id": "t3", "title": "Misc Note", "gist": "Extra", "turn_indices": [4], "level": "vague"},
        ]
        captured_user_prompt = []

        async def _fake_tok(texts):
            return [llm_client.estimate_token_count(t) for t in texts], False

        async def _fake_once(messages, **_kwargs):
            captured_user_prompt.append(messages[1]["content"])
            return json.dumps(
                {
                    "sections": [
                        {"id": "t1", "title": "Auth Spec", "level": "preserve_intent", "content": "Use JWT with 15m TTL."},
                        {"id": "t3", "title": "Misc Note", "level": "vague", "content": "Minor side note discussed."},
                    ]
                }
            )

        with (
            mock.patch.object(context_compactor, "chat_completion_once", side_effect=_fake_once),
            mock.patch.object(context_compactor, "tokenize_texts", side_effect=_fake_tok),
        ):
            preview = asyncio.run(
                context_compactor.generate_compaction_preview(
                    usage,
                    threads,
                    answers={"q1": "Yes, keep refresh token."},
                    questions=[{"id": "q1", "question": "Keep refresh token spec?"}],
                    custom_instructions="Keep exact TTL.",
                )
            )

        # Turn 2 ("Off-topic joke") belongs ONLY to discard thread t2 -> omitted from transcript
        self.assertNotIn("Off-topic joke", captured_user_prompt[0])
        self.assertIn("Discarded Topics", captured_user_prompt[0])
        self.assertIn("Off-topic Joke", captured_user_prompt[0])
        self.assertIn("Yes, keep refresh token.", captured_user_prompt[0])
        self.assertIn("### Preserved Intent", preview["summary_markdown"])
        self.assertIn("### Brief Context", preview["summary_markdown"])
        self.assertEqual(len(preview["sections"]), 2)
        self.assertEqual(len(preview["discarded"]), 1)


class CompactorEndpointsTests(_TempDbMixin, unittest.TestCase):
    def test_endpoints_404_503_and_apply_undo_lifecycle(self):
        async def _offline_tok(texts):
            return [llm_client.estimate_token_count(t) for t in texts], False

        async def _offline_status():
            return {"state": "offline", "n_ctx": None}

        with (
            mock.patch.object(context_compactor, "get_llama_status", side_effect=_offline_status),
            mock.patch.object(context_compactor, "tokenize_texts", side_effect=_offline_tok),
            mock.patch("app.routes.compaction.tokenize_texts", side_effect=_offline_tok),
            mock.patch("app.main.ensure_api_key"),
            TestClient(app, base_url="http://127.0.0.1") as client,
        ):
            # 1. Root page works
            r_root = client.get("/")
            self.assertEqual(r_root.status_code, 200)

            # 2. 404 on unknown conversation
            for ep in ("/context", "/compact/analyze", "/compact/apply", "/compact/undo"):
                r_404 = client.post(f"/api/conversations/missing-id{ep}", json={})
                self.assertEqual(r_404.status_code, 404)
            r_prev_404 = client.post("/api/conversations/missing-id/compact/preview", json={"threads": []})
            self.assertEqual(r_prev_404.status_code, 404)

            # 3. Create conversation & seed messages
            conv = client.post("/api/conversations", json={"title": "Smoke Chat"}).json()
            cid = conv["id"]
            m1 = asyncio.run(db.add_message(cid, "user", "Design database schema for compactor"))
            m2 = asyncio.run(db.add_message(cid, "assistant", "Created context_compactions table."))

            # 4. Context usage endpoint returns HTTP 200 + expected keys
            r_ctx = client.post(f"/api/conversations/{cid}/context", json={"draft_text": "hello"})
            self.assertEqual(r_ctx.status_code, 200)
            ctx_body = r_ctx.json()
            self.assertIn("breakdown", ctx_body)
            self.assertIn("active_turns", ctx_body)
            self.assertEqual(ctx_body["active_message_count"], 2)

            # 5. Analyze returns 503 when llama-server is offline
            with mock.patch.object(
                context_compactor,
                "chat_completion_once",
                side_effect=RuntimeError("llama-server is unreachable"),
            ):
                r_503 = client.post(f"/api/conversations/{cid}/compact/analyze", json={})
                self.assertEqual(r_503.status_code, 503)

                # All-discard preview succeeds with 200 even while llama-server is offline
                r_fast = client.post(
                    f"/api/conversations/{cid}/compact/preview",
                    json={
                        "threads": [
                            {"id": "t1", "title": "Schema", "turn_indices": [1, 2], "level": "discard"}
                        ]
                    },
                )
                self.assertEqual(r_fast.status_code, 200)
                self.assertEqual(r_fast.json()["tokens_after"], 0)

            # 6. Mocked analyze + preview + apply + undo flow
            analyze_json = json.dumps(
                {
                    "threads": [
                        {
                            "id": "t1",
                            "title": "Schema Design",
                            "gist": "context_compactions table",
                            "turn_indices": [1, 2],
                            "recommended_level": "preserve_intent",
                            "reason": "Core schema",
                        }
                    ],
                    "questions": [],
                }
            )
            preview_json = json.dumps(
                {
                    "sections": [
                        {
                            "id": "t1",
                            "title": "Schema Design",
                            "level": "preserve_intent",
                            "content": "Table context_compactions stores non-destructive checkpoints.",
                        }
                    ]
                }
            )
            with mock.patch.object(
                context_compactor,
                "chat_completion_once",
                side_effect=[analyze_json, preview_json],
            ):
                r_an = client.post(f"/api/conversations/{cid}/compact/analyze", json={})
                self.assertEqual(r_an.status_code, 200)
                self.assertEqual(len(r_an.json()["threads"]), 1)

                r_pr = client.post(
                    f"/api/conversations/{cid}/compact/preview",
                    json={"threads": [{**r_an.json()["threads"][0], "level": "preserve_intent"}]},
                )
                self.assertEqual(r_pr.status_code, 200)
                pr_data = r_pr.json()
                self.assertIn("### Preserved Intent", pr_data["summary_markdown"])

            r_ap = client.post(
                f"/api/conversations/{cid}/compact/apply",
                json={
                    "sections": [
                        {
                            "id": "t1",
                            "title": "Schema Design",
                            "level": "preserve_intent",
                            "content": "Edited: keep context_compactions WAL safe.",
                        }
                    ],
                    "discarded": [],
                    "covered_message_ids": [m1["id"], m2["id"]],
                    "tokens_before": 120,
                },
            )
            self.assertEqual(r_ap.status_code, 200)
            ap_data = r_ap.json()
            self.assertTrue(ap_data["ok"])
            self.assertIn("Edited: keep context_compactions WAL safe.", ap_data["compaction"]["summary_markdown"])
            self.assertEqual(ap_data["context"]["active_message_count"], 0)
            self.assertTrue(ap_data["context"]["has_active_compaction"])

            # Verify undo restores active messages non-destructively
            r_un = client.post(f"/api/conversations/{cid}/compact/undo")
            self.assertEqual(r_un.status_code, 200)
            un_data = r_un.json()
            self.assertIsNone(un_data["active_compaction"])
            self.assertEqual(un_data["context"]["active_message_count"], 2)


if __name__ == "__main__":
    unittest.main()
