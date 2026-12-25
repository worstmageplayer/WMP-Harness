import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HARNESS_DIR = Path(__file__).resolve().parents[1]
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from app import tools


class ToolSwitchTests(unittest.TestCase):
    def _run(self, name: str, args: dict, groups: list[str]) -> str:
        return asyncio.run(tools.execute_tool(name, args, {"enabled_tools": groups}))

    def test_tools_that_are_off_do_not_run(self) -> None:
        for name in ("fetch_url", "run_python", "workspace_write", "sandbox_shell", "change_settings"):
            with self.subTest(name):
                self.assertIn("turned off", self._run(name, {}, ["get_datetime", "unknown"]))
        self.assertIn("utc", self._run("get_datetime", {}, ["get_datetime"]))

    def test_what_counts_as_reading_private_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(tools, "WORKSPACE_DIR", Path(tmp)):
            self.assertFalse(tools.reads_private_files("run_python"))
            (Path(tmp) / "notes.txt").write_text("x")
            self.assertTrue(tools.reads_private_files("run_python"))
        for name in ("workspace_read", "sandbox_read_file", "sandbox_shell"):
            self.assertTrue(tools.reads_private_files(name), name)
        for name in ("web_search", "fetch_url", "workspace_write", "get_datetime"):
            self.assertFalse(tools.reads_private_files(name), name)

    def test_older_chats_go_by_the_tool_name(self) -> None:
        self.assertTrue(tools.event_read_private_files({"name": "workspace_read"}))
        self.assertTrue(tools.event_read_private_files({"name": "run_python"}))
        self.assertFalse(tools.event_read_private_files({"name": "run_python", "private": False}))
        self.assertFalse(tools.event_read_private_files({"name": "fetch_url"}))


if __name__ == "__main__":
    unittest.main()
