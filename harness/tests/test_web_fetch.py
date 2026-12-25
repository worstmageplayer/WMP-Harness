import asyncio
import sys
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

HARNESS_DIR = Path(__file__).resolve().parents[1]
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

import httpx

from app import web_fetch

DNS = {
    "site.example": ["93.184.215.14"],
    "home.example": ["192.168.1.1"],
    "mixed.example": ["93.184.215.14", "127.0.0.1"],
    "127.0.0.1": ["127.0.0.1"],
}


class WebFetchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.asked: list[httpx.Request] = []
        self.lookups: list[str] = []

        async def resolve(host: str, _port: int) -> list[str]:
            self.lookups.append(host)
            return DNS[host]

        patcher = mock.patch.object(web_fetch, "_resolve", resolve)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _fetch(self, url: str, answers: list[httpx.Response], limit: int = 1000) -> web_fetch.Fetched:
        def handler(request: httpx.Request) -> httpx.Response:
            self.asked.append(request)
            return answers[len(self.asked) - 1]

        return asyncio.run(web_fetch.fetch(url, limit, httpx.MockTransport(handler)))

    def test_only_public_addresses_count_as_public(self) -> None:
        for address in ("93.184.215.14", "2606:2800:21f:cb07:6820:80da:af6b:8b2c"):
            self.assertTrue(web_fetch.is_public(address), address)
        for address in (
            "127.0.0.1", "0.0.0.0", "10.0.0.1", "172.17.0.1", "192.168.0.1", "169.254.169.254", "100.64.0.1", "224.0.0.1",
            "::1", "::", "fe80::1%eth0", "fc00::1", "ff02::1", "::ffff:127.0.0.1", "64:ff9b::7f00:1", "2002:7f00:1::",
        ):
            self.assertFalse(web_fetch.is_public(address), address)

    def test_connects_to_the_address_that_was_checked(self) -> None:
        found = self._fetch("https://site.example/a?b=1", [httpx.Response(200, text="hello", headers={"content-type": "text/html"})])
        self.assertEqual((found.data, found.url, found.cut), (b"hello", "https://site.example/a?b=1", False))
        request: Any = self.asked[0]
        self.assertEqual(str(request.url), "https://93.184.215.14/a?b=1")
        self.assertEqual(request.headers["host"], "site.example")
        self.assertEqual(request.extensions["sni_hostname"], "site.example")
        self.assertEqual(self.lookups, ["site.example"])

    def test_private_and_mixed_addresses_are_refused(self) -> None:
        for url in ("http://home.example/", "http://mixed.example/", "http://router/"):
            with self.subTest(url), self.assertRaises(web_fetch.BlockedAddress):
                self._fetch(url, [])
        self.assertEqual(self.asked, [])

    def test_the_computers_own_address_is_refused(self) -> None:
        with mock.patch.object(web_fetch, "_own_addresses", lambda: {"93.184.215.14"}), self.assertRaises(web_fetch.BlockedAddress):
            self._fetch("http://site.example/", [])

    def test_every_redirect_is_checked(self) -> None:
        for target in ("http://home.example/", "http://127.0.0.1:8080/"):
            self.asked.clear()
            with self.subTest(target), self.assertRaises(web_fetch.BlockedAddress):
                self._fetch("http://site.example/", [httpx.Response(302, headers={"location": target})])
            self.assertEqual(len(self.asked), 1)
        self.asked.clear()
        found = self._fetch("http://site.example/a", [httpx.Response(302, headers={"location": "/b"}), httpx.Response(200, text="b")])
        self.assertEqual(found.url, "http://site.example/b")
        self.asked.clear()
        with self.assertRaisesRegex(ValueError, "Too many redirects"):
            self._fetch("http://site.example/", [httpx.Response(302, headers={"location": "/"})] * 9)

    def test_reading_stops_at_the_limit(self) -> None:
        sent = 0

        async def body() -> Any:
            nonlocal sent
            for _ in range(1000):
                sent += 100
                yield b"x" * 100

        found = self._fetch("http://site.example/", [httpx.Response(200, content=body())], limit=250)
        self.assertEqual((len(found.data), found.cut), (250, True))
        self.assertLess(sent, 1000)


if __name__ == "__main__":
    unittest.main()
