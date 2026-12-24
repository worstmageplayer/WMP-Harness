import base64
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from websockets.sync.client import connect

from live_harness import LiveHarness, wait_for

BROWSERS = (
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
    "brave",
    "brave-browser",
    "microsoft-edge",
    "microsoft-edge-stable",
    "vivaldi",
)
KEYS = {"Enter": 13, "Escape": 27, "Tab": 9}


def find_browser() -> str | None:
    chosen = os.environ.get("WMP_TEST_BROWSER")
    return shutil.which(chosen) if chosen else next(filter(None, map(shutil.which, BROWSERS)), None)


class Browser:
    def __init__(self, program: str) -> None:
        self._profile = tempfile.TemporaryDirectory(prefix="wmp_browser_", ignore_cleanup_errors=True)
        flags = [
            "--headless=new",
            "--remote-debugging-port=0",
            f"--user-data-dir={self._profile.name}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-networking",
            "--disable-component-update",
            "--disable-sync",
            "--no-proxy-server",
            "--force-prefers-reduced-motion",
        ]
        if os.geteuid() == 0:
            flags.append("--no-sandbox")
        self._log = Path(self._profile.name) / "browser.log"
        with open(self._log, "wb") as log:
            self._proc = subprocess.Popen([program, *flags, "about:blank"], stdout=log, stderr=log)
        found = wait_for(lambda: re.search(r"DevTools listening on (ws://\S+)", self._log.read_text(errors="replace")), "the browser", 30)
        address = urlsplit(found.group(1))
        self._connection = ExitStack()
        self._socket = self._connection.enter_context(connect(address.geturl(), sock=socket.create_connection((address.hostname, address.port)), max_size=None, open_timeout=10))
        self._next_id = 0

    def send(self, method: str, session: str | None = None, on_event: Any = None, **params: Any) -> Any:
        self._next_id += 1
        message = {"id": self._next_id, "method": method, "params": params}
        self._socket.send(json.dumps({**message, "sessionId": session} if session else message))
        while True:
            answer = json.loads(self._socket.recv(timeout=30))
            if answer.get("id") == self._next_id:
                if "error" in answer:
                    raise AssertionError(f"{method}: {answer['error']['message']}")
                return answer["result"]
            if on_event and answer.get("sessionId") == session:
                on_event(answer)

    def close(self) -> None:
        self._connection.close()
        self._proc.terminate()
        try:
            self._proc.wait(10)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            self._proc.wait()
        self._profile.cleanup()


class Page:
    def __init__(self, browser: Browser, url: str, width: int = 1366, height: int = 850) -> None:
        self._browser = browser
        self.url = url
        self.errors: list[str] = []
        self._context = browser.send("Target.createBrowserContext")["browserContextId"]
        self._target = browser.send("Target.createTarget", url="about:blank", browserContextId=self._context)["targetId"]
        self._session = browser.send("Target.attachToTarget", targetId=self._target, flatten=True)["sessionId"]
        for domain in ("Page", "Runtime", "DOM"):
            self._send(f"{domain}.enable")
        browser.send("Browser.grantPermissions", permissions=["clipboardReadWrite", "clipboardSanitizedWrite"], browserContextId=self._context)
        self._send("Emulation.setFocusEmulationEnabled", enabled=True)
        self.resize(width, height)
        self.open()

    def _send(self, method: str, **params: Any) -> Any:
        return self._browser.send(method, self._session, self._on_event, **params)

    def _on_event(self, event: dict[str, Any]) -> None:
        if event["method"] == "Runtime.exceptionThrown":
            details = event["params"]["exceptionDetails"]
            self.errors.append((details.get("exception") or {}).get("description") or details["text"])

    def open(self) -> None:
        self._send("Page.navigate", url=self.url)
        self.wait("document.readyState === 'complete' && document.querySelector('#status-label')?.textContent !== 'Connecting'", "the page to load")
        self.wait("document.querySelector('#preset-pills').children.length > 0", "the presets")
        time.sleep(0.2)

    def resize(self, width: int, height: int = 850) -> None:
        self._send("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=False)

    def js(self, code: str) -> Any:
        result = self._send("Runtime.evaluate", expression=code, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in result:
            details = result["exceptionDetails"]
            raise AssertionError((details.get("exception") or {}).get("description") or details["text"])
        return result["result"].get("value")

    def wait(self, condition: str, what: str = "", timeout: float = 10.0) -> Any:
        try:
            return wait_for(lambda: self.js(f"Promise.resolve({condition}).then(Boolean)"), what or condition, timeout)
        except AssertionError as exc:
            raise AssertionError(f"{exc}\nPage errors: {self.errors}\nScreenshot: {self.screenshot()}") from None

    def screenshot(self) -> str:
        path = Path(tempfile.gettempdir()) / f"wmp-page-{time.time_ns()}.png"
        path.write_bytes(base64.b64decode(self._send("Page.captureScreenshot", format="png")["data"]))
        return str(path)

    def _find(self, selector: str, text: str | None) -> str:
        wanted = json.dumps(text)
        return (
            f"[...document.querySelectorAll({json.dumps(selector)})].find((el) => el.checkVisibility({{ visibilityProperty: true }})"
            f" && ({wanted} === null || el.textContent.trim().includes({wanted})))"
        )

    def visible(self, selector: str, text: str | None = None) -> bool:
        return bool(self.js(f"Boolean({self._find(selector, text)})"))

    def wait_visible(self, selector: str, text: str | None = None, timeout: float = 10.0) -> None:
        self.wait(f"Boolean({self._find(selector, text)})", f"{selector} {text or ''} to show", timeout)

    def wait_hidden(self, selector: str, text: str | None = None) -> None:
        self.wait(f"!{self._find(selector, text)}", f"{selector} {text or ''} to go")

    def text(self, selector: str) -> str:
        return self.js(f"document.querySelector({json.dumps(selector)}).innerText.trim()")

    def texts(self, selector: str) -> list[str]:
        return self.js(f"[...document.querySelectorAll({json.dumps(selector)})].filter((el) => el.getClientRects().length).map((el) => el.innerText.trim())")

    def value(self, selector: str) -> str:
        return self.js(f"document.querySelector({json.dumps(selector)}).value")

    def checked(self, selector: str) -> bool:
        return self.js(f"document.querySelector({json.dumps(selector)}).checked")

    def _spot(self, selector: str, text: str | None) -> dict[str, Any] | None:
        return self.js(
            f"(() => {{ const el = {self._find(selector, text)}; if (!el) return null; el.scrollIntoView({{ block: 'nearest' }});"
            " const box = el.getBoundingClientRect(); const x = box.x + box.width / 2; const y = box.y + box.height / 2;"
            " const top = document.elementFromPoint(x, y);"
            " return { x, y, hit: Boolean(top && (el.contains(top) || top.contains(el))), top: top ? top.outerHTML.slice(0, 120) : '' }; })()"
        )

    def _steady_spot(self, selector: str, text: str | None) -> dict[str, Any] | None:
        first = self._spot(selector, text)
        time.sleep(0.03)
        return first if first and first == self._spot(selector, text) else None

    def click(self, selector: str, text: str | None = None) -> None:
        self.wait_visible(selector, text)
        spot = wait_for(lambda: self._steady_spot(selector, text), f"{selector} {text or ''} to hold still")
        if not spot["hit"]:
            raise AssertionError(f"{selector} {text or ''} is covered by {spot['top']}")
        for kind in ("mousePressed", "mouseReleased"):
            self._send("Input.dispatchMouseEvent", type=kind, x=spot["x"], y=spot["y"], button="left", clickCount=1)

    def press(self, key: str, *, shift: bool = False) -> None:
        info = {"key": key, "code": key, "windowsVirtualKeyCode": KEYS[key], "modifiers": 8 if shift else 0}
        text = {"text": "\r"} if key == "Enter" else {}
        self._send("Input.dispatchKeyEvent", type="keyDown", **info, **text)
        self._send("Input.dispatchKeyEvent", type="keyUp", **info)

    def type(self, text: str) -> None:
        self._send("Input.insertText", text=text)

    def fill(self, selector: str, text: str) -> None:
        self.js(f"(() => {{ const el = document.querySelector({json.dumps(selector)}); el.focus(); el.select(); }})()")
        if text:
            self.type(text)
        else:
            self.js("document.execCommand('delete')")

    def slide(self, selector: str, value: float) -> None:
        self.js(
            f"(() => {{ const el = document.querySelector({json.dumps(selector)}); el.value = {value};"
            " for (const name of ['input', 'change']) el.dispatchEvent(new Event(name, { bubbles: true })); })()"
        )

    def choose(self, selector: str, value: str) -> None:
        self.js(
            f"(() => {{ const el = document.querySelector({json.dumps(selector)}); el.value = {json.dumps(value)};"
            " el.dispatchEvent(new Event('change', { bubbles: true })); })()"
        )

    def attach(self, selector: str, *paths: Path) -> None:
        root = self._send("DOM.getDocument")["root"]["nodeId"]
        node = self._send("DOM.querySelector", nodeId=root, selector=selector)["nodeId"]
        self._send("DOM.setFileInputFiles", nodeId=node, files=[str(path) for path in paths])

    def answer(self, path: str, body: Any) -> None:
        self.js(
            "(() => { window.sent ||= []; const real = window.fetch; window.fetch = (url, options) => {"
            f" if (!String(url).startsWith({json.dumps(path)})) return real(url, options);"
            " if (options?.body) window.sent.push(JSON.parse(options.body));"
            f" return Promise.resolve(new Response({json.dumps(json.dumps(body))})); }}; }})()"
        )

    def clipboard(self) -> str:
        return self.js("navigator.clipboard.readText()")

    def close(self) -> None:
        self._browser.send("Target.disposeBrowserContext", browserContextId=self._context)


class PageCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        program = find_browser()
        if not program:
            raise unittest.SkipTest("No Chrome, Chromium, Brave, Edge or Vivaldi found. Set WMP_TEST_BROWSER to one")
        cls.h = LiveHarness()
        cls.addClassCleanup(cls.h.close)
        cls.browser = Browser(program)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self) -> None:
        self.h.llama.reset()
        self.h.set_docker("running")
        self.set_auto_titles(False)
        self.page = Page(self.browser, self.h.url)
        self.addCleanup(self.page.close)

    def tearDown(self) -> None:
        self.page.js("1")
        self.assertEqual(self.page.errors, [])

    def set_auto_titles(self, on: bool) -> None:
        self.h.call("POST", "/api/settings/harness", {"changes": {"auto_titles": on}})

    def chats(self) -> list[dict[str, Any]]:
        return self.h.call("GET", "/api/conversations")["conversations"]

    def send(self, text: str) -> None:
        self.page.fill("#prompt-input", text)
        self.page.press("Enter")

    def finished(self) -> None:
        self.page.wait("!document.querySelector('#btn-send').classList.contains('hidden') && !document.querySelector('.msg-live')", "the reply to finish")

    def say(self, text: str) -> None:
        before = len(self.page.texts("#messages .msg.assistant"))
        self.send(text)
        self.page.wait(f"document.querySelectorAll('#messages .msg.assistant').length > {before}", "the reply to start")
        self.finished()

    def new_chat(self) -> None:
        self.page.click("#btn-new-chat")
