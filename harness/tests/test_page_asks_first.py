import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from live_browser import PageCase
from live_harness import reply

ACTIVE = "document.activeElement.id"


class RunningReplyTests(PageCase):
    def setUp(self) -> None:
        super().setUp()
        self.page.wait_visible("#status-label", "Ready")
        self.h.llama.replies = [reply("one two three four", hold=True)]
        self.send("count")
        self.page.wait_visible(".md-body", "one two")
        self.page.click("#tab-btn-model")

    def test_restart_asks_first(self) -> None:
        calls = len(self.h.docker_calls())
        self.page.click("#btn-docker-restart")
        self.page.wait_visible("#confirm-modal", "A reply is still generating")
        self.assertEqual(self.page.js(ACTIVE), "btn-confirm-cancel")
        self.assertTrue(self.page.js("document.querySelector('.app-shell').inert"))
        self.page.press("Escape")
        self.page.wait_hidden("#confirm-modal")
        self.assertEqual(self.page.js(ACTIVE), "btn-docker-restart")
        self.assertFalse(self.page.js("document.querySelector('.app-shell').inert"))
        self.assertFalse(any("restart" in call for call in self.h.docker_calls()[calls:]))
        self.page.click("#btn-docker-restart")
        self.page.click("#btn-confirm-ok", "Restart")
        self.page.wait_visible(".toast", "Restarting llama-server complete.")

    def test_settings_window_stays_open_after_cancel(self) -> None:
        self.page.click("#btn-open-settings")
        self.page.wait("document.querySelector('#ctx-quick-chips').children.length > 0", "the settings")
        self.page.click("#btn-settings-save-restart")
        self.page.wait_visible("#confirm-modal")
        self.page.press("Escape")
        self.page.wait_hidden("#confirm-modal")
        self.assertTrue(self.page.visible("#settings-modal"))
        self.page.press("Escape")
        self.page.wait_hidden("#settings-modal")
        self.assertEqual(self.page.js(ACTIVE), "btn-open-settings")


class SmallMishapTests(PageCase):
    def test_stop_right_after_send(self) -> None:
        self.say("first")
        self.page.js(
            "(() => { const real = window.fetch; window.fetch = async (url, options) => {"
            " if (String(url).endsWith('/chat')) await new Promise((go) => setTimeout(go, 800)); return real(url, options); }; })()"
        )
        self.h.llama.replies = [reply("one two three four", hold=True)]
        self.send("second")
        self.page.click("#btn-stop")
        self.page.wait_visible(".msg-resume", "Stopped")
        self.assertTrue(self.page.visible("#btn-send"))

    def test_a_chat_that_cannot_load_leaves_the_open_one(self) -> None:
        self.say("keep me")
        kept = self.chats()[0]
        other = self.h.new_chat(title="Broken one")
        self.page.open()
        self.page.wait_visible(".conv-item", "Broken one")
        self.page.click(".conv-item", kept["title"])
        self.page.wait_visible(".msg.user", "keep me")
        self.page.js(
            "(() => { const real = window.fetch; window.fetch = (url, options) =>"
            f" String(url).endsWith('/{other}') ? Promise.resolve(new Response('', {{ status: 500 }})) : real(url, options); }})()"
        )
        self.page.click(".conv-item", "Broken one")
        self.page.wait_visible(".toast", "Could not open this chat")
        self.assertIn(kept["title"], self.page.text(".conv-item.active"))
        self.say("still here")
        self.assertEqual(len(self.h.chat(kept["id"])["messages"]), 4)

    def test_buttons_that_need_a_chat(self) -> None:
        self.new_chat()
        off = "['#btn-export', '#btn-open-compact', '#btn-context-meter'].map((sel) => document.querySelector(sel).disabled)"
        self.assertEqual(self.page.js(off), [True, True, True])
        self.say("hello")
        self.assertEqual(self.page.js(off), [False, False, False])

    def test_numbers_stay_in_range(self) -> None:
        self.say("hello")
        self.page.click("#tab-btn-controls")
        self.page.click("#advanced-params summary")
        self.page.fill("#num-top-p", "7")
        self.page.fill("#num-tool-steps", "0")
        self.say("again")
        self.assertEqual(self.h.llama.requests[-1]["top_p"], 1)

    def test_a_waiting_title_is_made_after_the_other_reply(self) -> None:
        self.set_auto_titles(True)
        self.page.open()
        self.h.llama.replies = [reply("alpha beta", hold=True), reply("quick")]
        self.send("slow chat")
        self.page.wait_visible(".md-body", "alpha")
        self.new_chat()
        self.h.llama.answers = ["First name", "Second name"]
        self.say("quick chat")
        self.h.llama.release.set()
        self.page.wait_visible(".conv-item", "First name")
        self.page.wait_visible(".conv-item", "Second name")


class RepoTests(PageCase):
    def setUp(self) -> None:
        super().setUp()
        if not self.h.call("GET", "/api/sandbox/status")["bwrap"]["available"]:
            self.skipTest("bubblewrap is not available")

    def allow(self, name: str) -> Path:
        repo = self.h.make_repo(name, {"a.txt": "one\n"})
        self.h.call("POST", "/api/sandbox/whitelist", {"path": str(repo), "confirm_risky": True})
        return repo

    def test_repo_chat_gets_its_own_title_and_keeps_typed_text(self) -> None:
        self.allow("shop")
        self.say("hello")
        self.page.click("#chat-title-input")
        self.page.fill("#chat-title-input", "Holiday plans")
        self.page.press("Enter")
        self.page.wait_visible(".conv-item", "Holiday plans")
        self.page.fill("#prompt-input", "half a thought")
        self.page.click("#nav-sandbox")
        self.page.click(".sb-repo-card button", "Start chat")
        self.page.wait("document.querySelector('#prompt-input').value.includes('shop')", "the prepared message")
        self.assertTrue(self.page.value("#prompt-input").startswith("half a thought\n\nWork on"))
        self.assertEqual(self.page.value("#chat-title-input"), "New chat")
        self.assertEqual([c["title"] for c in self.chats()][:2], ["New chat", "Holiday plans"])

    def test_web_tools_stay_off(self) -> None:
        self.allow("web")
        self.new_chat()
        self.say("hello")
        chat = self.chats()[0]["id"]
        self.page.wait_visible("#security-exfil-banner")
        self.page.click("#btn-exfil-disable-web")
        self.page.wait_hidden("#security-exfil-banner")
        self.page.wait(
            f"fetch('/api/conversations/{chat}').then((r) => r.json()).then((c) => !c.params.enabled_tools.includes('web_search'))", "the save"
        )

    def test_unmerged_work_is_not_deleted_at_once(self) -> None:
        repo = self.allow("work")
        chat = self.h.new_chat(title="t")
        self.h.run_tool(chat, "repo_sandbox", "sandbox_setup", {"repo_path": str(repo), "task_slug": "x"})
        self.h.run_tool(chat, "repo_sandbox", "sandbox_shell", {"repo_name": "work", "command": "echo hi > b.txt; git add -A; git commit -qm more"})
        bench = lambda: self.h.call("GET", "/api/sandbox/status")["workbenches"]
        self.assertTrue(bench()[0]["unmerged"])
        self.page.click("#tab-btn-workbench")
        self.page.click(".wb-mini-card button", "Remove")
        self.page.wait_visible("#confirm-modal", "work has 1 unmerged commit.")
        self.page.click("#btn-confirm-cancel")
        self.assertEqual(len(bench()), 1)
        self.assertTrue(self.h.call("POST", "/api/sandbox/handoff/work/merge", {"confirm": True})["merged"])
        self.assertFalse(bench()[0]["unmerged"])
        self.page.click(".wb-mini-card button", "Remove")
        self.page.wait_hidden(".wb-mini-card")
        self.assertEqual(bench(), [])


if __name__ == "__main__":
    unittest.main()
