import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HARNESS_DIR = Path(__file__).resolve().parents[1]
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from app import sandbox, tools


class TextEditTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        patcher = mock.patch.object(tools, "WORKSPACE_DIR", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _edit(self, **args) -> str:
        return asyncio.run(tools.execute_tool("workspace_edit", args))

    def test_replaces_only_the_matching_part(self) -> None:
        path = self.root / "a.py"
        path.write_text("x = 1\ny = 2\n")
        path.chmod(0o755)
        self.assertEqual(self._edit(path="a.py", old_text="y = 2", new_text="y = 3"), "Replaced 1 place in workspace/a.py")
        self.assertEqual(path.read_text(), "x = 1\ny = 3\n")
        self.assertEqual(path.stat().st_mode & 0o777, 0o755)
        self.assertEqual([p.name for p in self.root.iterdir()], ["a.py"])

    def test_refuses_missing_and_ambiguous_text(self) -> None:
        path = self.root / "a.py"
        path.write_text("a\na\n")
        self.assertIn("wasn't found", self._edit(path="a.py", old_text="b", new_text="c"))
        self.assertIn("appears 2 times", self._edit(path="a.py", old_text="a", new_text="c"))
        self.assertIn("can't be empty", self._edit(path="a.py", old_text="", new_text="c"))
        self.assertIn("nothing would change", self._edit(path="a.py", old_text="a", new_text="a"))
        self.assertEqual(path.read_text(), "a\na\n")
        self.assertIn("2 places", self._edit(path="a.py", old_text="a", new_text="c", replace_all="true"))
        self.assertEqual(path.read_text(), "c\nc\n")

    def test_keeps_windows_line_endings(self) -> None:
        path = self.root / "a.txt"
        path.write_bytes(b"one\r\ntwo\r\nthree\r\n")
        self._edit(path="a.txt", old_text="one\ntwo", new_text="1\n2")
        self.assertEqual(path.read_bytes(), b"1\r\n2\r\nthree\r\n")

    def test_refuses_binary_missing_and_outside_files(self) -> None:
        (self.root / "b.bin").write_bytes(b"\xff\xfeabc")
        self.assertIn("UTF-8", self._edit(path="b.bin", old_text="abc", new_text="d"))
        self.assertIn("does not exist", self._edit(path="no.txt", old_text="a", new_text="b"))
        self.assertIn("escapes", self._edit(path="../x", old_text="a", new_text="b"))

    def test_sandbox_edit_stays_inside_the_workbench(self) -> None:
        repo = self.root / "workbench" / "repo"
        repo.mkdir(parents=True)
        (repo / "a.py").write_text("x = 1\n")
        outside = self.root / "outside.py"
        outside.write_text("x = 1\n")
        with mock.patch.object(sandbox, "_workbench_dir", lambda: self.root / "workbench"):
            args = {"old_text": "x = 1", "new_text": "x = 2"}
            done = json.loads(asyncio.run(tools.execute_tool("sandbox_edit_file", {"path": str(repo / "a.py"), **args})))
            refused = asyncio.run(tools.execute_tool("sandbox_edit_file", {"path": str(outside), **args}))
        self.assertEqual((done["repo_name"], done["replaced"]), ("repo", 1))
        self.assertEqual((repo / "a.py").read_text(), "x = 2\n")
        self.assertIn("error", refused.lower())
        self.assertEqual(outside.read_text(), "x = 1\n")


if __name__ == "__main__":
    unittest.main()
