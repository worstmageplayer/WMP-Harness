import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HARNESS_DIR = Path(__file__).resolve().parents[1]
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from app import sandbox, tools


class ClipTests(unittest.TestCase):
    def test_short_output_is_unchanged(self):
        self.assertEqual(sandbox.output.clip("hello", 10), "hello")

    def test_long_output_keeps_start_and_end_and_says_code_ran(self):
        text = "START" + "x" * 50_000 + "ValueError: the real error"
        out = sandbox.output.clip(text, 1000)
        self.assertTrue(out.startswith("START"))
        self.assertTrue(out.endswith("ValueError: the real error"))
        self.assertIn(f"{len(text) - 1000:,} characters of output omitted", out)
        self.assertIn("The program ran in full", out)
        self.assertNotIn("truncated", out)


class WorkspaceReadTests(unittest.TestCase):
    def test_long_file_note_says_file_is_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "big.py").write_text("a" * 40_000, encoding="utf-8")
            with mock.patch.object(tools, "WORKSPACE_DIR", ws):
                out = asyncio.run(tools._tool_workspace_read("big.py"))
        self.assertIn("only the first 32,000 of 40,000 characters are shown", out)
        self.assertIn("The file on disk is complete", out)


if __name__ == "__main__":
    unittest.main()
