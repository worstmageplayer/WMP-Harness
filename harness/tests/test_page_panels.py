import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from live_browser import PageCase
from live_harness import reply, wait_for

OTHER = "acme/Other-GGUF"


class ModelTabTests(PageCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.h.add_model(OTHER, "Q8_0")

    def setUp(self) -> None:
        super().setUp()
        self.page.click("#tab-btn-model")
        self.page.wait_visible(".mitem", "Other")

    def _row(self, name: str) -> str:
        return self.page.js(f"[...document.querySelectorAll('.mitem')].find((el) => el.textContent.includes('{name}')).innerText")

    def _button(self, name: str) -> str:
        return f"button[aria-label*='{name}'].mgo"

    def test_start_stop_and_switch(self) -> None:
        self.page.wait_visible("#status-label", "Ready")
        self.assertIn("Running", self._row("Test-Model"))
        self.page.click(self._button("Stop Test-Model"))
        self.page.wait_visible("#status-label", "Stopped")
        self.assertTrue(self.page.js("document.querySelector('#btn-docker-restart').disabled"))
        self.page.click(self._button("Start Other"))
        self.page.wait_visible(self._button("Stop Other"))
        self.assertIn("Running", self._row("Other"))
        self.assertEqual(self.h.read_env()["MODEL_REPO"], OTHER)
        self.page.click(self._button("Start Test-Model"))
        self.page.wait_visible(self._button("Stop Test-Model"))
        before = len(self.h.docker_calls())
        self.page.click("#btn-docker-restart")
        wait_for(lambda: any("--force-recreate" in call for call in self.h.docker_calls()[before:]), "the restart")

    def test_copy_the_api_key(self) -> None:
        self.page.click("#btn-copy-api-key")
        self.page.wait_visible("#toast-container, .toast", "Key copied")
        self.assertEqual(self.page.clipboard(), self.h.read_env()["LLAMA_API_KEY"])

    def test_flags_are_saved_per_model(self) -> None:
        self.page.click(".mpick", "Other")
        self.page.click("#model-flags")
        self.page.fill("#model-flags", "--lazy-mode off")
        self.page.press("Enter")
        self.page.wait_visible("#model-fold-status", "Saved")
        self.page.click(".mpick", "Test-Model")
        self.assertEqual(self.page.value("#model-flags"), "--lazy-mode on")
        self.page.click(".mpick", "Other")
        self.assertEqual(self.page.value("#model-flags"), "--lazy-mode off")
        self.page.click(".mpick", "Other")
        self.assertFalse(self.page.visible("#model-fold"))

    def test_add_model_shows_lookup_errors(self) -> None:
        self.page.click("#btn-add-model")
        self.page.fill("#add-model-ref", "nope")
        self.page.press("Enter")
        self.page.wait("document.querySelector('#add-model-status').textContent.trim()", "the error")
        self.assertTrue(self.page.js("document.querySelector('#btn-model-download').disabled"))
        self.page.click("#btn-add-model-close")
        self.page.wait_hidden("#add-model-modal")

    def test_add_model_from_a_lookup(self) -> None:
        quants = [
            {"id": "Q4_K_M", "size_bytes": 5_000_000_000, "max_ctx": 32768, "state": "available"},
            {"id": "F16", "size_bytes": 90_000_000_000, "max_ctx": None, "state": "available"},
        ]
        answer = {"repo": "acme/New-GGUF", "alias": "New", "arch": "qwen", "disk_free_bytes": 10**12, "extra_args": "", "quants": quants}
        self.page.answer("/api/models/lookup", answer)
        self.page.answer("/api/models/download", {})
        self.page.click("#btn-add-model")
        self.page.fill("#add-model-ref", "acme/New-GGUF")
        self.page.press("Enter")
        self.page.click("#add-model-quants button", "Q4_K_M")
        self.assertTrue(self.page.visible("#add-model-quants button", "Too big"))
        self.page.fill("#add-model-flags", "--lazy-mode off")
        self.page.click("#btn-model-download")
        self.page.wait_hidden("#add-model-modal")
        self.assertEqual(self.page.js("window.sent"), [{"repo": "acme/New-GGUF", "quant": "Q4_K_M", "extra_args": "--lazy-mode off"}])

    def _open_settings(self) -> None:
        self.page.click("#btn-open-settings")
        self.page.wait("document.querySelector('#ctx-quick-chips').children.length > 0", "the settings")

    def test_server_settings(self) -> None:
        self._open_settings()
        self.page.fill("#set-ctx-size", "16384")
        self.page.click("#settings-modal .stepper-btn[data-dir='1']")
        self.assertEqual(self.page.value("#set-ctx-size"), "17408")
        self.page.choose("#set-default-preset", "fast")
        self.page.click("#btn-settings-save")
        self.page.wait_hidden("#settings-modal")
        self.assertEqual(self.h.read_env()["CTX_SIZE"], "17408")
        self.page.click("#btn-new-chat")
        self.page.click("#tab-btn-controls")
        self.assertEqual(self.page.text("#preset-pills .active"), "Fast")
        self.page.open()
        self.page.click("#tab-btn-model")
        self._open_settings()
        self.assertEqual(self.page.value("#set-ctx-size"), "17408")
        self.page.choose("#set-default-preset", "thinking")
        before = len(self.h.docker_calls())
        self.page.click("#btn-settings-save-restart")
        self.page.wait_hidden("#settings-modal")
        self.assertTrue(any("--force-recreate" in call for call in self.h.docker_calls()[before:]))

    def test_an_empty_number_is_not_saved(self) -> None:
        self._open_settings()
        self.page.fill("#set-ctx-size", "")
        self.page.click("#btn-settings-save")
        self.page.wait_visible(".toast", "Context size must be")
        self.assertTrue(self.page.visible("#settings-modal"))
        self.page.click("#btn-settings-close")

    def test_the_running_model_is_not_called_missing(self) -> None:
        status = self.h.call("GET", "/api/status")
        rows = [{**r, "state": "missing"} for r in status["library"]]
        self.page.answer("/api/status", {**status, "library": rows})
        self.page.wait_visible(".mitem", "Not downloaded")
        self.assertIn("Running", self._row("Test-Model"))
        self.assertNotIn("Not downloaded", self._row("Test-Model"))

    def test_largest_context_that_fits(self) -> None:
        fit = self.h.call("GET", "/api/settings/max-context")
        self._open_settings()
        self.page.click("#btn-ctx-max-fit")
        self.page.wait(f"document.querySelector('#set-ctx-size').value === '{fit['max_fit_ctx']}'", "the largest size")
        self.assertFalse(self.page.visible(f"#ctx-quick-chips [data-ctx='{fit['max_fit_ctx']}']"))
        smallest = min(fit["presets"])
        self.page.click(f"#ctx-quick-chips [data-ctx='{smallest}']")
        self.assertEqual(self.page.value("#set-ctx-size"), str(smallest))

    def test_banner_says_what_the_server_is_doing(self) -> None:
        self.page.wait_hidden("#server-banner")
        self.page.click(self._button("Stop Test-Model"))
        self.page.wait_visible("#server-banner", "stopped")
        status = self.h.call("GET", "/api/status")
        download = {"summary": "Downloading Test-Model", "percent": 40, "downloaded_bytes": 4, "total_bytes": 10, "speed_bps": 1, "eta_seconds": 6}
        self.page.answer("/api/status", {**status, "download": {**download, "active": True}})
        self.page.wait_visible("#server-banner", "Downloading Test-Model")
        self.assertEqual(self.page.js("document.querySelector('#banner-download-bar').style.width"), "40%")
        self.assertTrue(self.page.visible("#banner-download-meter"))

    def test_logs(self) -> None:
        self.page.click("#btn-open-logs")
        self.page.wait_visible("#logs-output", "main: server is listening")
        self.page.click("#btn-logs-clear")
        self.assertEqual(self.page.text("#logs-output"), "")
        self.page.press("Escape")
        self.page.wait_hidden("#logs-modal")

    def test_a_missing_docker_is_shown(self) -> None:
        broken = self.h.docker_dir / "broken"
        broken.touch()
        self.addCleanup(broken.unlink)
        self.h.set_docker("gone")
        self.page.open()
        self.page.click("#tab-btn-model")
        self.page.wait(f"document.querySelector(\"{self._button('Start Test-Model')}\")?.disabled", "the button to be off")


class SandboxViewTests(PageCase):
    def test_add_a_folder_and_start_a_repo_chat(self) -> None:
        repo = self.h.make_repo("shop", {"a.txt": "one\n"})
        self.page.click("#nav-sandbox")
        self.page.fill("#sb-whitelist-input", str(repo / "missing"))
        self.page.press("Enter")
        self.page.wait_visible("#sb-whitelist-error")
        self.page.fill("#sb-whitelist-input", str(repo))
        self.page.click("#btn-sb-whitelist-add")
        self.page.wait("document.querySelector('.sb-repo-card') || !document.querySelector('#sb-risk-confirm-box').classList.contains('hidden')", "an answer")
        if self.page.visible("#sb-risk-confirm-box"):
            self.assertTrue(self.page.js("document.querySelector('#btn-sb-confirm-risky').disabled"))
            self.page.click("#chk-sb-confirm-risky")
            self.page.click("#btn-sb-confirm-risky")
        self.page.wait_visible("#sb-repos-list", "shop")
        self.assertIn(str(repo), self.page.text("#sb-whitelist-list"))
        self.assertIn("main", self.page.text(".sb-repo-card .branch"))
        self.page.click(".sb-repo-card button", "Start chat")
        self.page.wait("document.querySelector('#prompt-input').value.includes('shop')", "the prepared message")
        self.assertTrue(self.page.visible("#chat-view"))
        self.assertEqual(self.page.text("#preset-pills .active"), "Repo")
        self.assertEqual(self.h.chat(self.chats()[0]["id"])["preset"], "sandbox")
        self.page.click("#preset-pills button", "General")
        self.page.click("#security-exfil-banner #btn-exfil-disable-web")
        self.page.wait_hidden("#security-exfil-banner")
        self.say("no web")
        self.assertFalse({"web_search", "fetch_url"} & {tool["function"]["name"] for tool in self.h.llama.requests[0]["tools"]})
        if self.h.call("GET", "/api/sandbox/status")["bwrap"]["available"]:
            self.h.run_tool(self.chats()[0]["id"], "repo_sandbox", "sandbox_setup", {"repo_path": str(repo)})
            self.page.click("#tab-btn-workbench")
            self.page.wait_visible("#drawer-workbench-list", "shop")
            self.page.click("#nav-sandbox")
            self.page.wait_visible("#sb-workbenches-list", "shop")
        self.page.click("#nav-sandbox")
        self.page.click(".sb-dir-item button", "Remove")
        self.page.wait_hidden(".sb-dir-item")


class SystemViewTests(PageCase):
    def test_a_failed_refresh_is_not_called_updated(self) -> None:
        self.page.click("#nav-tm")
        self.page.wait_visible("#tm-updated-label", "Updated")
        self.page.js("window.fetch = async () => new Response('{}', { status: 500 })")
        self.page.wait_visible("#tm-updated-label", "Could not refresh")

    def test_sorting_with_the_keyboard(self) -> None:
        self.page.click("#nav-tm")
        self.page.js("document.querySelector('th[data-sort=cpu_pct] button').focus()")
        self.page.press("Enter")
        self.assertEqual(self.page.js("document.querySelector('th[data-sort=cpu_pct]').getAttribute('aria-sort')"), "descending")

    def test_process_list(self) -> None:
        seconds = str(1000 + os.getpid())
        proc = subprocess.Popen(["sleep", seconds])
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        (self.h.home / "gpu_apps").write_text(f"{proc.pid}, 512\n")
        self.page.click("#nav-tm")
        self.page.wait_visible("#tm-gpu-name", "Test")
        self.assertFalse(self.page.visible("#harness-drawer:not(.collapsed)"))
        self.page.wait("document.querySelector('#tm-cpu-cores').children.length > 0", "the cores")
        self.page.click("#btn-tm-autorefresh")
        self.page.click("#btn-tm-allpids")
        self.page.fill("#tm-search", f"sleep {seconds}")
        self.page.wait_visible("#tm-proc-tbody tr", f"PID {proc.pid} ")
        row = f"[...document.querySelectorAll('#tm-proc-tbody tr')].find((el) => el.textContent.includes('PID {proc.pid} '))"
        self.assertIn("512", self.page.js(f"{row}.innerText"))
        self.page.click(".tm-table th[data-sort='name']")
        names = self.page.texts("#tm-proc-tbody .proc-name")
        self.assertEqual(names, sorted(names, key=str.lower))
        if self.page.js(f"!{row}.querySelector('.btn-end')"):
            self.skipTest("this process is protected here")
        self.page.click(".btn-end")
        self.page.wait_visible(".btn-confirm")
        self.page.press("Escape")
        self.page.wait_hidden(".btn-confirm")
        self.assertIsNone(proc.poll())
        self.page.click(".btn-end")
        self.page.click(".btn-confirm")
        self.assertIsNotNone(proc.wait(10))
        self.page.wait(f"!{row}", "the row to go")


class CompareViewTests(PageCase):
    def test_run_and_stop(self) -> None:
        if not self.h.call("GET", "/api/sandbox/status")["bwrap"]["available"]:
            self.skipTest("bubblewrap is not available")
        self.h.add_model(OTHER, "Q8_0")
        self.page.open()
        self.page.click("#nav-compare")
        self.page.wait("document.querySelectorAll('.compare-entry').length === 1", "the first row")
        self.assertTrue(self.page.js("document.querySelector('.compare-entry button').disabled"))
        self.page.click("#btn-compare-add")
        self.assertEqual(self.page.js("document.querySelectorAll('.compare-entry').length"), 2)
        self.page.choose(".compare-entry:last-child select", self.page.value(".compare-entry select"))
        self.page.click("#compare-repeats button", "3")
        self.assertEqual(self.page.text("#compare-repeats .active"), "3")
        self.page.click("#compare-repeats button", "1")
        self.page.click(".compare-entry:last-child button")
        self.assertEqual(self.page.js("document.querySelectorAll('.compare-entry').length"), 1)
        self.h.llama.replies = [reply("word " * 40, hold=True)]
        self.page.click("#btn-compare-run")
        self.page.wait_visible("#btn-compare-run", "Stop")
        self.page.wait_visible("#compare-feed", "word word", timeout=30)
        self.assertTrue(self.page.visible("#compare-status", "Test-Model"))
        self.page.click("#btn-compare-run")
        self.page.wait_visible("#btn-compare-run", "Run", timeout=20)
        self.page.wait_visible("#compare-results-body tr", "Test-Model")
        self.assertTrue(self.page.visible("#compare-matrix"))


class FilesAndQuitTests(PageCase):
    def test_workspace_files(self) -> None:
        upload = self.h.home / "report one.txt"
        upload.write_text("hello")
        self.page.click("#tab-btn-workspace")
        self.page.attach("#workspace-upload-input", upload)
        self.page.wait_visible("#workspace-list a", "report one.txt")
        link = self.page.js("document.querySelector('#workspace-list a').getAttribute('href')")
        self.assertEqual(self.h.request("GET", link).body, b"hello")

    def test_quit_names_what_is_running(self) -> None:
        status = self.h.call("GET", "/api/status")
        self.page.answer("/api/status", {**status, "comparing": True})
        self.page.wait_visible("#server-banner", "Compare is running")
        self.page.click("#btn-quit-harness")
        self.assertEqual(self.page.text("#quit-modal-warn"), "Compare is still running and will stop.")
        self.page.press("Escape")

    def test_quit(self) -> None:
        self.page.click("#btn-quit-harness")
        self.page.press("Escape")
        self.page.wait_hidden("#quit-modal")
        self.addCleanup(self.h.start)
        self.page.click("#btn-quit-harness")
        self.page.click("#btn-quit-confirm")
        self.page.wait_visible("#shutdown-overlay")
        wait_for(self.h.exited, "the harness to quit")


class LayoutTests(PageCase):
    def _sideways(self) -> int:
        return self.page.js("document.documentElement.scrollWidth - window.innerWidth")

    def test_every_view_fits_every_width(self) -> None:
        self.page.click("#btn-new-chat")
        self.h.llama.replies = [reply("```\n" + "wide " * 80 + "\n```\n\n" + "x" * 300)]
        self.say("wide")
        for width in (360, 768, 1024, 1366, 1920):
            self.page.resize(width)
            self.page.open()
            for nav, view in (("chat", "chat"), ("sandbox", "sandbox"), ("tm", "task-manager"), ("compare", "compare")):
                with self.subTest(width=width, view=view):
                    if width < 768:
                        self.page.click(".view:not(.hidden) .btn-icon[aria-label='Toggle sidebar']")
                    self.page.click(f"#nav-{nav}")
                    self.page.wait_visible(f"#{view}-view")
                    self.assertLessEqual(self._sideways(), 0)

    def test_panels_become_overlays(self) -> None:
        self.page.resize(1024)
        self.page.wait("document.querySelector('#harness-drawer').classList.contains('collapsed')", "the drawer to close")
        self.page.click("#btn-toggle-drawer")
        self.page.click("#tab-btn-controls")
        self.page.press("Escape")
        self.page.wait("document.querySelector('#harness-drawer').classList.contains('collapsed')", "the drawer to close")
        self.page.resize(390)
        self.page.wait("document.querySelector('#sidebar').classList.contains('collapsed')", "the sidebar to close")
        self.page.click("#btn-toggle-sidebar")
        self.page.click("#btn-new-chat")
        self.page.wait("document.querySelector('#sidebar').classList.contains('collapsed')", "the sidebar to close")
        self.say("small screen")
        self.page.resize(1366)
        self.page.wait("!document.querySelector('#sidebar').classList.contains('collapsed') && !document.querySelector('#harness-drawer').classList.contains('collapsed')", "both panels to come back")


if __name__ == "__main__":
    unittest.main()
