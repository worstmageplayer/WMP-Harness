import base64
import json
import re
import sqlite3
import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from live_harness import LiveHarness, reply

Events = list[tuple[str, dict[str, Any]]]
PIXEL = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\0" * 32).decode()


def names(events: Events) -> list[str]:
    out: list[str] = []
    for name, _ in events:
        if not out or out[-1] != name:
            out.append(name)
    return out


def text_of(events: Events, kind: str = "content_delta") -> str:
    return "".join(data["text"] for name, data in events if name == kind)


class LiveChatCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.harness = LiveHarness()
        cls.addClassCleanup(cls.harness.close)

    def setUp(self) -> None:
        self.h = self.harness
        self.h.llama.reset()
        self.conv_id = self.h.new_chat()
        self.url = f"/api/conversations/{self.conv_id}"

    def _last(self) -> dict[str, Any]:
        return self.h.chat(self.conv_id)["messages"][-1]

    def _start_held(self, text: str = "one two three four") -> Any:
        self.h.llama.replies = [reply(text, hold=True)]
        events = self.h.stream("POST", f"{self.url}/chat", {"message": "hi"})
        self.assertEqual(next(events)[0], "status")
        self.assertTrue(self.h.llama.holding.wait(10))
        return events


class ReplyTests(LiveChatCase):
    def test_a_plain_reply(self) -> None:
        self.h.llama.replies = [reply("All **good** here.", think="Let me see.")]
        events = self.h.say(self.conv_id, "How are you?")
        self.assertEqual(names(events), ["status", "prompt_progress", "thinking_delta", "content_delta", "metrics", "done"])
        self.assertEqual((text_of(events), text_of(events, "thinking_delta")), ("All **good** here.", "Let me see."))
        self.assertEqual(events[0][1], {"text": "Thinking...", "step": 1, "limit": 16})
        done = events[-1][1]
        self.assertEqual((done["truncated"], done["stop_reason"]), (False, None))

        user, answer = self.h.chat(self.conv_id)["messages"]
        self.assertEqual((user["role"], user["content"]), ("user", "How are you?"))
        self.assertEqual((answer["id"], answer["content"], answer["thinking"]), (done["message_id"], "All **good** here.", "Let me see."))
        metrics = answer["metrics"]
        self.assertEqual((metrics["model"], metrics["gen_tps"], metrics["prompt_tps"], metrics["prompt_tokens"]), ("Test-Model", 50.0, 900.0, 60))
        self.assertEqual(metrics["run"]["tokens"], 6)

    def test_settings_reach_the_model(self) -> None:
        self.h.say(
            self.conv_id,
            "hi",
            tools=["get_datetime"],
            system_prompt="Be brief.",
            temperature=0.3,
            top_p=0.7,
            top_k=5,
            min_p=0.1,
            presence_penalty=0.4,
            max_tokens=300,
            enable_thinking=True,
            reasoning_effort="xhigh",
        )
        sent = self.h.llama.requests[0]
        self.assertEqual(sent["messages"], [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "hi"}])
        self.assertEqual(
            {key: sent[key] for key in ("temperature", "top_p", "top_k", "min_p", "presence_penalty", "max_tokens", "tool_choice")},
            {"temperature": 0.3, "top_p": 0.7, "top_k": 5, "min_p": 0.1, "presence_penalty": 0.4, "max_tokens": 300, "tool_choice": "auto"},
        )
        self.assertEqual(sent["chat_template_kwargs"], {"enable_thinking": True, "reasoning_effort": "high"})
        self.assertEqual([t["function"]["name"] for t in sent["tools"]], ["get_datetime"])

        self.h.say(self.conv_id, "hi", preset="fast")
        sent = self.h.llama.requests[1]
        self.assertEqual(sent["chat_template_kwargs"], {"enable_thinking": False})
        self.assertNotIn("tools", sent)
        self.assertNotIn("max_tokens", sent)

    def test_tool_groups_offer_the_same_tools(self) -> None:
        offered = {}
        for group in self.h.call("GET", "/api/status")["tool_groups"]:
            self.h.say(self.conv_id, "hi", tools=[group["id"]])
            offered[group["id"]] = [t["function"]["name"] for t in self.h.llama.requests[-1]["tools"]]
        self.assertEqual(
            offered,
            {
                "web_search": ["web_search"],
                "fetch_url": ["fetch_url"],
                "run_python": ["run_python"],
                "workspace_files": ["workspace_list", "workspace_read", "workspace_write", "workspace_edit"],
                "repo_sandbox": [
                    "sandbox_list_repos",
                    "sandbox_setup",
                    "sandbox_list_files",
                    "sandbox_read_file",
                    "sandbox_write_file",
                    "sandbox_edit_file",
                    "sandbox_shell",
                    "sandbox_handoff",
                ],
                "get_datetime": ["get_datetime"],
                "harness_help": ["harness_help", "harness_status"],
                "harness_settings": ["get_settings", "change_settings", "save_preset"],
            },
        )

    def test_a_tool_result_goes_back_to_the_model(self) -> None:
        call = ("workspace_write", {"path": "notes/a.txt", "content": "hello"})
        self.h.llama.replies = [reply("I will save it.", think="Save.", tools=[call]), reply("Saved.")]
        events = self.h.say(self.conv_id, "Save hello", tools=["workspace_files"])
        self.assertEqual(
            names(events),
            ["status", "prompt_progress", "thinking_delta", "content_delta", "tool_call_delta", "status", "tool_call", "tool_result", "status"]
            + ["prompt_progress", "content_delta", "metrics", "done"],
        )
        started = next(data for name, data in events if name == "tool_call")
        finished = next(data for name, data in events if name == "tool_result")
        self.assertEqual((started["name"], started["arguments"], started["note"]), (call[0], call[1], "I will save it."))
        self.assertEqual(finished["id"], started["id"])
        self.assertEqual((self.h.data / "workspace/notes/a.txt").read_text(), "hello")

        asked, result = self.h.llama.requests[1]["messages"][-2:]
        self.assertEqual((asked["content"], asked["reasoning_content"]), ("I will save it.", "Save."))
        self.assertEqual(json.loads(asked["tool_calls"][0]["function"]["arguments"]), call[1])
        self.assertEqual(result, {"role": "tool", "tool_call_id": started["id"], "content": finished["result"]})

        saved = self._last()
        self.assertEqual((saved["content"], len(saved["tool_events"])), ("Saved.", 1))
        self.assertEqual([(s["thinking"], s["note"], len(s["tools"])) for s in saved["metrics"]["steps"]], [("Save.", "I will save it.", 1)])

        self.h.say(self.conv_id, "And now?")
        earlier = self.h.llama.requests[2]["messages"]
        self.assertEqual([m["role"] for m in earlier], ["system", "user", "assistant", "tool", "assistant", "user"])

    def test_several_tools_in_one_step_run_in_order(self) -> None:
        self.h.llama.replies = [
            reply(tools=[("workspace_write", {"path": "x.txt", "content": "1"}), ("workspace_read", {"path": "x.txt"})]),
            reply("ok"),
        ]
        events = self.h.say(self.conv_id, "go", tools=["workspace_files"])
        self.assertEqual([data["name"] for name, data in events if name == "tool_result"], ["workspace_write", "workspace_read"])
        self.assertEqual([data["result"] for name, data in events if name == "tool_result"][1], "1")

    def test_broken_tool_calls_are_explained_to_the_model(self) -> None:
        self.h.llama.replies = [reply(tools=[("workspace_read", '{"path": ')]), reply(tools=[("no_such_tool", {})]), reply("ok")]
        events = self.h.say(self.conv_id, "go", tools=["workspace_files"])
        results = [data["result"] for name, data in events if name == "tool_result"]
        self.assertIn("not valid JSON", results[0])
        self.assertEqual(results[1], "Error: Unknown tool 'no_such_tool'")
        self.assertEqual(self._last()["content"], "ok")

    def test_think_tags_inside_the_text_become_thinking(self) -> None:
        self.h.llama.replies = [reply("<think>quiet part</think>loud part")]
        events = self.h.say(self.conv_id, "hi")
        self.assertEqual((text_of(events, "thinking_delta"), text_of(events)), ("quiet part", "loud part"))
        self.assertEqual((self._last()["thinking"], self._last()["content"]), ("quiet part", "loud part"))

    def test_a_think_tag_in_the_answer_stays_text(self) -> None:
        for think, text in (("", "Use `<think>` to reason.</think> Done."), ("Hm.", "<think> is a tag")):
            with self.subTest(text):
                self.h.llama.replies = [reply(text, think=think)]
                events = self.h.say(self.conv_id, "hi")
                self.assertEqual((text_of(events, "thinking_delta"), text_of(events)), (think, text))

    def test_attachments_are_sent_and_saved(self) -> None:
        files = [
            {"name": "a.md", "content": "File body"},
            {"name": "p.png", "kind": "image", "data": f"data:image/png;base64,{PIXEL}", "width": 10, "height": 10},
        ]
        self.h.say(self.conv_id, "Look", attachments=files)
        plain = self.h.llama.requests[-1]["messages"][-1]["content"]
        self.assertIsInstance(plain, str)
        self.assertIn("File body", plain)
        self.assertNotIn(PIXEL, plain)

        self.h.llama.vision = True
        self.h.say(self.conv_id, "Look again", attachments=files)
        parts = self.h.llama.requests[-1]["messages"][-1]["content"]
        self.assertEqual(parts[-1] if parts[-1]["type"] == "image_url" else parts[0], {"type": "image_url", "image_url": {"url": files[1]["data"]}})
        saved = self.h.chat(self.conv_id)["messages"][-2]["attachments"]
        self.assertEqual([(a["name"], a.get("content", "")) for a in saved], [("a.md", "File body"), ("p.png", "")])

    def test_an_empty_message_is_refused(self) -> None:
        self.assertEqual(self.h.request("POST", f"{self.url}/chat", {"message": "  "}).status, 400)
        self.assertEqual(self.h.chat(self.conv_id)["messages"], [])


class StoppedReplyTests(LiveChatCase):
    def _continue(self, **fields: Any) -> Events:
        return list(self.h.stream("POST", f"{self.url}/messages/{self._last()['id']}/continue", fields))

    def test_stop_keeps_what_was_written_and_can_continue(self) -> None:
        events = self._start_held()
        self.assertEqual(self.h.call("POST", f"{self.url}/stop"), {"stopped": True})
        self.assertEqual(list(events)[-1][1]["stop_reason"], "stopped")
        saved = self._last()
        self.assertEqual((saved["content"], saved["truncated"], saved["stop_reason"]), ("one two", True, "stopped"))
        self.assertEqual(self.h.call("POST", f"{self.url}/stop"), {"stopped": False})

        self.h.llama.replies = [reply(" five six")]
        resumed = self._continue()
        sent = self.h.llama.requests[-1]
        self.assertTrue(sent["continue_final_message"])
        self.assertEqual(sent["messages"][-1], {"role": "assistant", "content": "one two"})
        self.assertEqual(text_of(resumed), " five six")
        whole = self._last()
        self.assertEqual((whole["id"], whole["content"], whole["truncated"]), (saved["id"], "one two five six", False))
        res = self.h.request("POST", f"{self.url}/messages/{saved['id']}/continue", {})
        self.assertEqual(res.status, 409)

    def test_output_limit(self) -> None:
        self.h.llama.replies = [reply("half an", finish="length"), reply(" answer")]
        done = self.h.say(self.conv_id, "hi")[-1][1]
        self.assertEqual((done["truncated"], done["stop_reason"]), (True, "length"))
        self._continue()
        self.assertEqual(self._last()["content"], "half an answer")

    def test_tool_call_cut_off_by_the_output_limit(self) -> None:
        self.h.llama.replies = [reply(tools=[("workspace_write", '{"path": "cut.txt", "conte')], finish="length")]
        events = self.h.say(self.conv_id, "hi", tools=["workspace_files"])
        self.assertIn("cut off", next(data["result"] for name, data in events if name == "tool_result"))
        self.assertEqual(events[-1][1]["stop_reason"], "length")
        self.assertFalse((self.h.data / "workspace/cut.txt").exists())

    def test_tool_step_limit(self) -> None:
        look = reply(tools=[("get_datetime", {})])
        self.h.llama.replies = [look, look, reply("Finished.")]
        events = self.h.say(self.conv_id, "hi", tools=["get_datetime"], max_tool_steps=2)
        self.assertEqual(events[-1][1]["stop_reason"], "max_tool_steps")
        self.assertEqual(len(self.h.llama.requests), 2)
        self._continue(enabled_tools=["get_datetime"], max_tool_steps=2)
        saved = self._last()
        self.assertEqual((saved["content"], len(saved["tool_events"]), saved["truncated"]), ("Finished.", 2, False))
        self.assertEqual([m["role"] for m in self.h.llama.requests[2]["messages"][2:]], ["assistant", "tool", "assistant", "tool"])

    def test_model_errors_are_shown_and_can_be_retried(self) -> None:
        self.h.llama.replies = [reply(fail=(500, "out of memory"))]
        events = self.h.say(self.conv_id, "hi")
        self.assertEqual(names(events), ["status", "error", "metrics", "done"])
        self.assertIn("out of memory", events[1][1]["message"])
        self.assertIn("out of memory", self._last()["metrics"]["error"])
        self._continue()
        self.assertEqual((self._last()["content"], self._last()["truncated"]), ("Hello there.", False))

    def test_a_reply_without_an_ending_is_interrupted(self) -> None:
        self.h.llama.replies = [reply("only half", cut=True)]
        events = self.h.say(self.conv_id, "hi")
        self.assertIn("stopped in the middle", dict(events)["error"]["message"])
        self.assertEqual((self._last()["content"], self._last()["truncated"]), ("only half", True))

    def test_a_page_can_leave_and_come_back(self) -> None:
        self._start_held().close()
        self.assertEqual(self.h.call("GET", "/api/status")["running_chats"], [self.conv_id])
        conv = self.h.chat(self.conv_id)
        self.assertEqual((conv["running"], conv["messages"][-1]["content"], conv["messages"][-1]["truncated"]), (True, "", False))
        self.assertEqual(self.h.request("POST", f"{self.url}/chat", {"message": "again"}).status, 409)
        self.assertEqual(self.h.request("POST", f"{self.url}/compact/apply", {}).status, 409)

        back = self.h.stream("GET", f"{self.url}/stream")
        first = [next(back) for _ in range(3)]
        self.assertEqual(names(first), ["status", "prompt_progress", "content_delta"])
        self.assertEqual((first[2][1]["text"], first[2][1]["count"]), ("one two", 2))
        self.h.llama.release.set()
        rest = list(back)
        self.assertEqual((text_of(rest), rest[-1][0]), (" three four", "done"))
        self.assertEqual(self._last()["content"], "one two three four")
        self.assertEqual(self.h.request("GET", f"{self.url}/stream").status, 404)

    def test_two_chats_can_reply_at_once(self) -> None:
        events = self._start_held()
        other = self.h.new_chat()
        self.assertEqual(text_of(self.h.say(other, "hi")), "Hello there.")
        self.h.llama.release.set()
        self.assertEqual(text_of(list(events)), "one two three four")

    def test_deleting_a_chat_ends_its_reply(self) -> None:
        events = self._start_held()
        self.h.call("DELETE", self.url)
        list(events)
        self.assertNotIn(self.conv_id, [c["id"] for c in self.h.call("GET", "/api/conversations")["conversations"]])
        self.assertEqual(self.h.call("GET", "/api/status")["running_chats"], [])

    def test_a_restart_keeps_the_reply(self) -> None:
        events = self._start_held()
        self.h.stop()
        list(events)
        self.h.start()
        saved = self._last()
        self.assertEqual((saved["content"], saved["truncated"], saved["stop_reason"]), ("one two", True, "stopped"))
        self.h.llama.release.clear()
        self.h.llama.replies = [reply(" three")]
        self._continue()
        self.assertEqual(self._last()["content"], "one two three")


class ChatRecordTests(LiveChatCase):
    def test_titles(self) -> None:
        self.h.say(self.conv_id, "Tell me about   whales")
        self.assertEqual((self.h.chat(self.conv_id)["title"], self.h.chat(self.conv_id)["title_state"]), ("Tell me about whales", "pending"))
        self.h.llama.answers = ['"Whale facts."']
        made = self.h.call("POST", f"{self.url}/auto-title")
        self.assertEqual((made["title"], made["title_state"], made["generated"]), ("Whale facts", "auto", True))
        self.assertFalse(self.h.call("POST", f"{self.url}/auto-title")["generated"])
        self.assertEqual(self.h.call("PATCH", self.url, {"title": "Mine"})["title_state"], "manual")
        self.h.say(self.conv_id, "More")
        self.assertEqual(self.h.chat(self.conv_id)["title"], "Mine")

        other = self.h.new_chat()
        self.h.say(other, "hi")
        self.h.call("POST", "/api/settings/harness", {"changes": {"auto_titles": False}})
        self.assertFalse(self.h.call("POST", f"/api/conversations/{other}/auto-title")["generated"])
        self.h.call("POST", "/api/settings/harness", {"changes": {"auto_titles": True}})
        self.assertEqual([c["id"] for c in self.h.call("GET", "/api/conversations")["conversations"]][:2], [other, self.conv_id])

    def test_export(self) -> None:
        self.h.llama.replies = [reply("Look:\n\n- one", tools=[("get_datetime", {})]), reply("It is **late**.")]
        self.h.say(self.conv_id, "What time?", tools=["get_datetime"])
        text = self.h.request("GET", f"{self.url}/export").text
        self.assertTrue(text.startswith("# What time?\n"))
        self.assertLess(text.index("## User\n\nWhat time?"), text.index("It is **late**."))
        self.h.say(self.conv_id, "Read it", attachments=[{"name": "notes.md", "content": "x"}])
        text = self.h.request("GET", f"{self.url}/export").text
        self.assertIn("notes.md", text)
        self.assertIn("get_datetime", text)

    def test_one_damaged_message_leaves_the_chat_usable(self) -> None:
        self.h.say(self.conv_id, "hi")
        with sqlite3.connect(self.h.data / "harness.db") as conn:
            conn.execute("UPDATE messages SET metrics_json = '{broken', attachments_json = '[{' WHERE conversation_id = ?", (self.conv_id,))
        self.assertEqual([m["content"] for m in self.h.chat(self.conv_id)["messages"]], ["hi", "Hello there."])
        self.h.say(self.conv_id, "still there?")
        self.assertEqual(self._last()["content"], "Hello there.")

    def test_context_numbers_add_up(self) -> None:
        self.h.say(self.conv_id, "hi")
        usage = self.h.call("POST", f"{self.url}/context", {"enabled_tools": ["get_datetime"], "draft_text": "a longer draft"})
        self.assertEqual(usage["used_tokens"], sum(usage["breakdown"].values()))
        self.assertEqual(usage["remaining_tokens"], usage["n_ctx"] - usage["used_tokens"])
        self.assertTrue(usage["exact"])
        self.assertGreater(usage["breakdown"]["tool_schemas"], 0)
        self.assertGreater(usage["breakdown"]["draft"], 0)

    def test_compact_replaces_old_messages_and_can_be_undone(self) -> None:
        for text in ("About cats", "About dogs"):
            self.h.say(self.conv_id, text)
        ids = [m["id"] for m in self.h.chat(self.conv_id)["messages"]]
        self.h.llama.answers = [
            "Sure! ```json\n"
            + json.dumps(
                {
                    "threads": [
                        {"id": "t1", "title": "Cats", "turn_indices": [1, 2], "recommended_level": "preserve_intent"},
                        {"id": "t2", "title": "Dogs", "turn_indices": [3, 4], "recommended_level": "discard"},
                    ]
                }
            )
            + "\n```",
            {"sections": [{"id": "t1", "title": "Cats", "content": "Cats purr"}]},
        ]
        found = self.h.call("POST", f"{self.url}/compact/analyze", {"custom_instructions": "Mind the cats"})
        self.assertEqual([(t["title"], t["recommended_level"]) for t in found["threads"]], [("Cats", "preserve_intent"), ("Dogs", "discard")])
        self.assertIn("Mind the cats", self.h.llama.requests[-1]["messages"][-1]["content"])
        threads = [{**t, "level": t["recommended_level"]} for t in found["threads"]]
        preview = self.h.call("POST", f"{self.url}/compact/preview", {"threads": threads})
        self.assertEqual([(s["title"], s["level"], s["content"]) for s in preview["sections"]], [("Cats", "preserve_intent", "Cats purr")])
        self.assertEqual([d["title"] for d in preview["discarded"]], ["Dogs"])
        self.assertEqual(preview["covered_message_ids"], ids)
        self.assertEqual(self.h.chat(self.conv_id)["active_compaction"], None)

        body = {"sections": preview["sections"], "discarded": preview["discarded"], "covered_message_ids": ids}
        applied = self.h.call("POST", f"{self.url}/compact/apply", body)
        self.assertEqual(len(applied["conversation"]["messages"]), 4)
        self.h.say(self.conv_id, "Go on")
        sent = self.h.llama.requests[-1]["messages"]
        self.assertEqual([m["role"] for m in sent], ["system", "user"])
        self.assertIn("Cats purr", sent[0]["content"])
        self.assertNotIn("Dogs", sent[0]["content"])

        undone = self.h.call("POST", f"{self.url}/compact/undo", {})
        self.assertIsNone(undone["conversation"]["active_compaction"])
        self.h.say(self.conv_id, "Go on")
        self.assertEqual(len(self.h.llama.requests[-1]["messages"]), 8)

    def test_compact_says_when_the_model_fails(self) -> None:
        self.h.say(self.conv_id, "hi")
        self.h.llama.answers = [500]
        self.assertEqual(self.h.request("POST", f"{self.url}/compact/analyze", {}).status, 503)
        self.h.llama.answers = ["no json here"]
        found = self.h.call("POST", f"{self.url}/compact/analyze", {})
        self.assertTrue(found["parse_fallback"] and found["threads"][0]["unread"])
        threads = [{**t, "level": "standard"} for t in found["threads"]]
        self.h.llama.answers = ['{"sections": [{"id": "t1", "content": "half']
        res = self.h.request("POST", f"{self.url}/compact/preview", {"threads": threads})
        self.assertEqual((res.status, res.json()["detail"]), (503, "The model's answer couldn't be read. Try again."))


class SettingsTests(LiveChatCase):
    def _change(self, changes: dict[str, Any], **fields: Any) -> tuple[dict[str, Any], dict[str, Any]]:
        self.h.llama.replies = [reply(tools=[("change_settings", {"changes": changes, "reason": "asked"})]), reply("Done.")]
        events = self.h.say(self.conv_id, "change it", tools=["harness_settings"], **fields)
        result = json.loads(next(data["result"] for name, data in events if name == "tool_result"))
        return next(data for name, data in events if name == "settings_change"), result

    def _status_of(self, change_id: str) -> str:
        return self.h.call("GET", f"/api/settings/changes/{change_id}")["change"]["status"]

    def test_the_model_can_change_the_chat_settings(self) -> None:
        card, result = self._change({"temperature": 0.2, "top_k": 7})
        self.assertEqual((card["status"], card["source"], card["reason"]), ("applied", "model", "asked"))
        self.assertEqual([(i["label"], i["old"], i["new"]) for i in card["items"]], [("Temperature", "1", "0.2"), ("Top-k", "20", "7")])
        self.assertEqual((result["change_id"], result["settings_card"]), (card["id"], True))
        conv = self.h.chat(self.conv_id)
        self.assertEqual((conv["params"]["temperature"], conv["params"]["top_k"]), (0.2, 7))
        self.assertEqual(conv["setting_changes"][card["id"]]["status"], "applied")
        undone = self.h.call("POST", f"/api/settings/changes/{card['id']}/undo")
        self.assertEqual((undone["change"]["status"], undone["chat"]["temperature"]), ("undone", 1.0))
        self.assertEqual(self.h.request("POST", f"/api/settings/changes/{card['id']}/undo").status, 409)
        self.assertEqual(self.h.request("POST", f"/api/settings/changes/{card['id']}/explode").status, 404)

    def test_bigger_changes_wait_for_a_click(self) -> None:
        card, _ = self._change({"system_prompt": "Talk like a pirate."})
        self.assertEqual(card["status"], "pending")
        self.assertNotIn("pirate", self.h.chat(self.conv_id)["system_prompt"])
        applied = self.h.call("POST", f"/api/settings/changes/{card['id']}/apply")
        self.assertEqual((applied["change"]["status"], applied["chat"]["system_prompt"]), ("applied", "Talk like a pirate."))
        self.assertEqual(self.h.chat(self.conv_id)["system_prompt"], "Talk like a pirate.")
        card, _ = self._change({"system_prompt": "Shout."})
        self.h.call("POST", f"/api/settings/changes/{card['id']}/dismiss")
        self.assertEqual((self._status_of(card["id"]), self.h.chat(self.conv_id)["system_prompt"]), ("dismissed", "Talk like a pirate."))
        listed = self.h.call("GET", f"/api/settings/changes?conversation_id={self.conv_id}")["changes"]
        self.assertEqual([c["status"] for c in listed], ["dismissed", "applied"])

    def test_wrong_values_are_refused_with_a_reason(self) -> None:
        answer = self.h.run_tool(self.conv_id, "harness_settings", "change_settings", {"changes": {"temperature": 9, "colour": "red"}})
        self.assertIn("temperature", answer)
        self.assertIn("colour", answer)
        self.assertEqual(self.h.request("POST", "/api/settings/harness", {"changes": {"default_preset": "none"}}).status, 400)

    def test_chat_settings_are_kept_per_chat(self) -> None:
        params = {
            "preset": "fast",
            "system_prompt": "Be brief.",
            "enabled_tools": ["get_datetime", "unknown", "get_datetime"],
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
        self.assertEqual(self.h.call("PUT", f"{self.url}/params", params), {"ok": True})
        conv = self.h.chat(self.conv_id)
        shown = {**conv["params"], "preset": conv["preset"], "system_prompt": conv["system_prompt"]}
        self.assertEqual(shown, {**params, "enabled_tools": ["get_datetime"]})
        self.assertEqual(self.h.chat(self.h.new_chat())["preset"], "thinking")

    def test_own_presets(self) -> None:
        saved = self.h.call("POST", "/api/presets", {"name": "Calm", "conversation_id": self.conv_id})
        self.assertIn("custom-calm", [p["id"] for p in saved["presets"]])
        self.h.call("POST", "/api/settings/harness", {"changes": {"default_preset": "custom-calm"}})
        left = self.h.call("DELETE", "/api/presets/custom-calm")
        self.assertNotIn("custom-calm", [p["id"] for p in left["presets"]])
        self.assertEqual(self.h.call("GET", "/api/status")["harness_settings"]["default_preset"], "thinking")
        change = self.h.call("GET", "/api/settings/changes")["changes"][0]
        back = self.h.call("POST", f"/api/settings/changes/{change['id']}/undo")
        self.assertIn("custom-calm", [p["id"] for p in back["presets"]])
        self.assertEqual(back["harness_settings"]["default_preset"], "custom-calm")
        self.h.call("DELETE", "/api/presets/custom-calm")
        self.assertEqual(self.h.request("POST", "/api/presets", {"name": " "}).status, 400)


class ToolTests(LiveChatCase):
    def _tool(self, group: str, name: str, **args: Any) -> str:
        return self.h.run_tool(self.conv_id, group, name, args)

    def test_workspace_files(self) -> None:
        self.assertEqual(self._tool("workspace_files", "workspace_write", path="t/a.py", content="x = 1\n"), "Saved 6 characters to workspace/t/a.py")
        self.assertIn("t/a.py", self._tool("workspace_files", "workspace_list"))
        self.assertIn("Replaced 1 place", self._tool("workspace_files", "workspace_edit", path="t/a.py", old_text="1", new_text="2"))
        self.assertEqual(self._tool("workspace_files", "workspace_read", path="t/a.py"), "x = 2\n")
        self.assertIn("does not exist", self._tool("workspace_files", "workspace_read", path="none.txt"))
        self.assertIn("Tool execution error (workspace_edit)", self._tool("workspace_files", "workspace_edit", path="t/a.py", old_text="9", new_text="2"))
        self.h.data.joinpath("workspace/big.txt").write_text("y" * 40000)
        self.assertIn("only the first 32,000 of 40,000", self._tool("workspace_files", "workspace_read", path="big.txt"))

    def test_help_and_status(self) -> None:
        self.assertIn("Compact", self._tool("harness_help", "harness_help", topic="compact"))
        self.assertIn("Test-Model", self._tool("harness_help", "harness_status", part="overview"))
        self.assertIn("temperature", self._tool("harness_settings", "get_settings"))

    def test_web_tools_report_a_dead_connection(self) -> None:
        self.assertTrue(self._tool("web_search", "web_search", query="cats").startswith("Web search failed"))
        self.assertTrue(self._tool("fetch_url", "fetch_url", url="http://example.com/").startswith("Failed to fetch URL"))
        self.assertIn("must start with http", self._tool("fetch_url", "fetch_url", url="ftp://example.com/"))

    def _ask_web(self, answer: str, *, attachments: list[dict[str, Any]] | None = None) -> tuple[list[dict[str, Any]], str]:
        self.h.llama.replies = [reply(tools=[("fetch_url", {"url": "http://example.com/?q=1"})]), reply("Done.")]
        body = {"message": "go", "enabled_tools": ["fetch_url", "workspace_files"], "attachments": attachments or []}
        asked, result = [], ""
        for name, data in self.h.stream("POST", f"{self.url}/chat", body):
            if name == "web_request":
                asked.append(data)
                self.assertEqual(self.h.request("POST", f"{self.url}/web-answer", {"id": "other", "answer": answer}).status, 409)
                self.h.call("POST", f"{self.url}/web-answer", {"id": data["id"], "answer": answer})
            elif name == "tool_result":
                result = data["result"]
        return asked, result

    def test_the_web_needs_a_yes_after_private_files_were_read(self) -> None:
        self.assertEqual(self._ask_web("no")[0], [])
        self.h.data.joinpath("workspace/diary.txt").write_text("private")
        self._tool("workspace_files", "workspace_read", path="diary.txt")
        asked, result = self._ask_web("no")
        self.assertEqual([(a["name"], a["target"]) for a in asked], [("fetch_url", "http://example.com/?q=1")])
        self.assertIn("didn't allow this web request", result)
        asked, result = self._ask_web("once")
        self.assertEqual(len(asked), 1)
        self.assertTrue(result.startswith("Failed to fetch URL"), result)
        self.assertEqual(len(self._ask_web("chat")[0]), 1)
        self.assertEqual(self._ask_web("no")[0], [])

    def test_the_web_needs_a_yes_after_an_attachment(self) -> None:
        self.assertEqual(len(self._ask_web("no", attachments=[{"name": "a.txt", "content": "private"}])[0]), 1)

    def test_a_waiting_web_request_can_be_stopped(self) -> None:
        self.h.llama.replies = [reply(tools=[("fetch_url", {"url": "http://example.com/"})])]
        body = {"message": "go", "enabled_tools": ["fetch_url"], "attachments": [{"name": "a.txt", "content": "x"}]}
        for name, data in self.h.stream("POST", f"{self.url}/chat", body):
            if name == "web_request":
                self.assertTrue(self.h.call("POST", f"{self.url}/stop")["stopped"])
        self.assertEqual(self.h.chat(self.conv_id)["messages"][-1]["metrics"]["stop_reason"], "stopped")

    def test_a_tool_that_is_off_is_not_run(self) -> None:
        self.assertIn("turned off", self._tool("get_datetime", "workspace_write", path="off.txt", content="x"))
        self.assertFalse(self.h.data.joinpath("workspace/off.txt").exists())

    def test_settings_wait_for_apply_after_an_earlier_web_page(self) -> None:
        self._tool("fetch_url", "fetch_url", url="http://example.com/")
        out = json.loads(self._tool("harness_settings", "change_settings", changes={"temperature": 0.4}))
        self.assertEqual(out["status"], "pending")

    def test_python(self) -> None:
        if not self.h.call("GET", "/api/sandbox/status")["bwrap"]["available"]:
            self.skipTest("bubblewrap is not available")
        self.h.data.joinpath("workspace/in.txt").write_text("5")
        out = json.loads(self._tool("run_python", "run_python", code="n = int(open('in.txt').read())\nopen('out.txt', 'w').write(str(n * 2))\nprint(n)"))
        self.assertEqual((out["exit_code"], out["stdout"].strip()), (0, "5"), out)
        self.assertEqual(self.h.data.joinpath("workspace/out.txt").read_text(), "10")
        out = json.loads(self._tool("run_python", "run_python", code="1/0"))
        self.assertNotEqual(out["exit_code"], 0)
        self.assertIn("ZeroDivisionError", out["stderr"])

    def test_the_date(self) -> None:
        self.assertTrue(re.match(r"\d{4}-\d\d-\d\d", json.loads(self._tool("get_datetime", "get_datetime"))["readable"]))


if __name__ == "__main__":
    unittest.main()
