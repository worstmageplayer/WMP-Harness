import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

HARNESS_DIR = Path(__file__).resolve().parents[1]
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from app import context_compactor, history


def _reply(result: str = "RESULT", msg_id: str = "m2", call_id: str = "c1") -> dict:
    return {
        "id": msg_id,
        "role": "assistant",
        "content": "The port is 80.",
        "tool_events": [{"id": call_id, "name": "workspace_read", "arguments": {"path": "a.ini"}, "result": result}],
        "metrics": {
            "steps": [
                {"thinking": "look first", "note": "Reading it.", "tools": [call_id]},
                {"thinking": "now answer", "note": "", "tools": []},
            ]
        },
    }


class ReplayTests(unittest.TestCase):
    def test_steps_are_sent_back_in_order(self) -> None:
        call = {
            "id": "c1",
            "type": "function",
            "function": {"name": "workspace_read", "arguments": json.dumps({"path": "a.ini"})},
        }
        self.assertEqual(
            history.replay_assistant(_reply()),
            [
                {"role": "assistant", "content": "Reading it.", "reasoning_content": "look first", "tool_calls": [call]},
                {"role": "tool", "tool_call_id": "c1", "content": "RESULT"},
                {"role": "assistant", "content": "The port is 80.", "reasoning_content": "now answer"},
            ],
        )

    def test_old_replies_without_steps_stay_plain(self) -> None:
        self.assertEqual(
            history.replay_assistant({"content": "hi", "tool_events": [{"id": "x"}], "metrics": {}}),
            [{"role": "assistant", "content": "hi"}],
        )
        self.assertEqual(history.replay_assistant({"content": "", "metrics": {}}), [])

    def test_reply_stopped_after_a_tool_has_no_empty_answer(self) -> None:
        reply = _reply()
        reply["content"] = ""
        reply["metrics"]["steps"] = reply["metrics"]["steps"][:1]
        self.assertEqual([m["role"] for m in history.replay_assistant(reply)], ["assistant", "tool"])


class ImageContentTests(unittest.TestCase):
    IMAGE = {"name": "a.jpg", "kind": "image", "data": "data:image/jpeg;base64,AAAA", "width": 640, "height": 320}

    def test_image_is_sent_as_a_part_before_the_text(self) -> None:
        self.assertEqual(
            history.user_content("what is it?", [self.IMAGE]),
            [
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AAAA"}},
                {"type": "text", "text": "what is it?"},
            ],
        )

    def test_text_model_gets_a_note_instead(self) -> None:
        content = history.user_content("what is it?", [self.IMAGE], vision=False)
        self.assertIn("a.jpg", content)
        self.assertNotIn("base64", content)

    def test_image_tokens_follow_its_size(self) -> None:
        self.assertEqual(history.image_tokens(self.IMAGE), 200)


class TrimTests(unittest.TestCase):
    def _messages(self) -> list[dict]:
        conv = {"messages": []}
        for i in range(4):
            conv["messages"].append({"id": f"u{i}", "role": "user", "content": f"question {i}"})
            conv["messages"].append(_reply("x" * 8000, f"a{i}", f"c{i}"))
        return history.build_history(conv, "sys")

    def _fit(self, messages: list[dict], n_ctx: int, keys: set[str]) -> list[dict]:
        async def count(texts):
            return [len(t) // 4 for t in texts], True

        with mock.patch.object(history, "tokenize_texts", count):
            return asyncio.run(history.fit_to_context(messages, None, n_ctx, keys))

    def test_nothing_changes_while_it_fits(self) -> None:
        messages, keys = self._messages(), set()
        self.assertEqual(self._fit(messages, 100_000, keys), messages)
        self.assertEqual(keys, set())

    def test_oldest_results_go_first_and_the_latest_stays(self) -> None:
        messages, keys = self._messages(), set()
        fitted = self._fit(messages, 9000, keys)
        results = [m["content"] for m in fitted if m["role"] == "tool"]
        self.assertIn("Old workspace_read result removed", results[0])
        self.assertEqual(results[-1], "x" * 8000)
        self.assertLess(sum(len(history.message_text(m)) for m in fitted) / 4, 9000 * history.TRIM_ABOVE)
        self.assertEqual(self._fit(messages, 9000, keys), fitted)
        self.assertEqual(len(messages), len(fitted))

    def test_one_huge_latest_result_is_clipped(self) -> None:
        messages = history.build_history({"messages": [{"id": "u", "role": "user", "content": "q"}, _reply("y" * 60000)]}, "")
        fitted = self._fit(messages, 4000, set())
        self.assertIn("characters removed to save context", fitted[2]["content"])
        self.assertLess(len(fitted[2]["content"]), 3000)


class ContextMeterTests(unittest.TestCase):
    def test_tool_work_counts_towards_the_context(self) -> None:
        async def usage(result: str) -> int:
            conv = {"id": f"meter-{len(result)}", "messages": [_reply(result)]}
            with mock.patch.object(context_compactor, "get_llama_status", mock.AsyncMock(return_value={"n_ctx": 32768})):
                return (await context_compactor.compute_context_usage(conv, system_prompt=""))["used_tokens"]

        self.assertGreater(asyncio.run(usage("z" * 3800)), asyncio.run(usage("z")) + 500)


if __name__ == "__main__":
    unittest.main()
