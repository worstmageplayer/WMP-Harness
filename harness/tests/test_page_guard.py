import sys
import unittest
from pathlib import Path

HARNESS_DIR = Path(__file__).resolve().parents[1]
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from starlette.testclient import TestClient

from app.main import app

OWN = "http://127.0.0.1:3000"


class PageGuardTests(unittest.TestCase):
    def _status(self, method: str = "GET", path: str = "/api/undo/none", base: str = OWN, **headers: str) -> int:
        client = TestClient(app, base_url=base)
        return client.request(method, path, headers={key.replace("_", "-"): value for key, value in headers.items()}).status_code

    def test_own_addresses_are_let_in(self) -> None:
        for base in (OWN, "http://localhost:3000", "http://[::1]:3000", "http://127.0.0.1"):
            with self.subTest(base):
                self.assertEqual(self._status(path="/", base=base), 200)
                self.assertEqual(self._status("POST", base=base, origin=base, sec_fetch_site="same-origin"), 409)

    def test_other_host_names_are_refused(self) -> None:
        for base in ("http://evil.example:3000", "http://127.0.0.1.evil.example", "http://192.168.1.5:3000", "http://localhost.evil.example"):
            with self.subTest(base):
                self.assertEqual(self._status(path="/", base=base), 403)

    def test_other_websites_are_refused(self) -> None:
        for origin in ("https://evil.example", "null", "http://127.0.0.1:5173", "http://localhost:3000", "https://127.0.0.1:3000"):
            with self.subTest(origin):
                self.assertEqual(self._status("POST", origin=origin), 403)
        for site in ("cross-site", "same-site"):
            with self.subTest(site):
                self.assertEqual(self._status(sec_fetch_site=site), 403)
                self.assertEqual(self._status("POST", path="/", sec_fetch_site=site, sec_fetch_mode="navigate"), 403)

    def test_a_link_from_another_website_opens_the_page(self) -> None:
        self.assertEqual(self._status(path="/", sec_fetch_site="cross-site", sec_fetch_mode="navigate"), 200)
        self.assertEqual(self._status(path="/", sec_fetch_site="cross-site", sec_fetch_mode="no-cors"), 403)

    def test_every_answer_limits_what_the_page_may_load(self) -> None:
        client = TestClient(app, base_url=OWN)
        for path in ("/", "/static/app.js", "/api/undo/none"):
            with self.subTest(path):
                headers = client.get(path).headers
                self.assertIn("default-src 'self'", headers["content-security-policy"])
                self.assertNotIn("http", headers["content-security-policy"])
                self.assertEqual(headers["x-content-type-options"], "nosniff")


if __name__ == "__main__":
    unittest.main()
