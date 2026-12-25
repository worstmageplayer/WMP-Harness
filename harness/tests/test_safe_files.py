import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HARNESS_DIR = Path(__file__).resolve().parents[1]
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from app import safe_files, tools
from app.safe_files import UnsafePathError, read_bytes, replace_bytes, write_bytes


class SafeFileTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root, self.outside = base / "root", base / "outside"
        self.root.mkdir()
        self.outside.mkdir()
        (self.outside / "note.txt").write_text("private")

    def test_reads_and_writes_plain_files(self) -> None:
        path = self.root / "a" / "b" / "c.txt"
        write_bytes(self.root, path, b"first version")
        write_bytes(self.root, path, b"second")
        self.assertEqual(read_bytes(self.root, path, 100), (b"second", 6))
        self.assertEqual(read_bytes(self.root, path, 3), (b"sec", 6))
        replace_bytes(self.root, path, b"second", b"third")
        self.assertEqual(path.read_bytes(), b"third")
        with self.assertRaisesRegex(ValueError, "changed"):
            replace_bytes(self.root, path, b"second", b"x")
        self.assertEqual([item.name for item in path.parent.iterdir()], ["c.txt"])

    def test_links_are_not_followed(self) -> None:
        (self.root / "file").symlink_to(self.outside / "note.txt")
        (self.root / "folder").symlink_to(self.outside)
        for path in (self.root / "file", self.root / "folder" / "note.txt", self.root / "folder" / "new" / "x.txt"):
            with self.subTest(path.name):
                for use in (
                    lambda: read_bytes(self.root, path, 10),
                    lambda: write_bytes(self.root, path, b"x"),
                    lambda: replace_bytes(self.root, path, b"private", b"x"),
                ):
                    with self.assertRaises(UnsafePathError):
                        use()
        self.assertEqual([item.name for item in self.outside.iterdir()], ["note.txt"])
        self.assertEqual((self.outside / "note.txt").read_text(), "private")

    def test_pipes_are_refused_without_waiting(self) -> None:
        pipe = self.root / "pipe"
        os.mkfifo(pipe)
        with self.assertRaises(UnsafePathError):
            write_bytes(self.root, pipe, b"x")
        with self.assertRaises(UnsafePathError):
            read_bytes(self.root, pipe, 10)

    def test_a_link_that_appears_after_the_check_is_refused(self) -> None:
        checked = self.root / "notes.txt"
        real = tools.safe_workspace_path

        def check_then_swap(*args):
            path = real(*args)
            checked.unlink(missing_ok=True)
            checked.symlink_to(self.outside / "note.txt")
            return path

        with mock.patch.object(tools, "WORKSPACE_DIR", self.root), mock.patch.object(tools, "safe_workspace_path", check_then_swap):
            for name, args in (
                ("workspace_read", {"path": "notes.txt"}),
                ("workspace_write", {"path": "notes.txt", "content": "x"}),
                ("workspace_edit", {"path": "notes.txt", "old_text": "private", "new_text": "x"}),
            ):
                with self.subTest(name):
                    checked.unlink(missing_ok=True)
                    checked.write_text("mine")
                    out = asyncio.run(tools.execute_tool(name, args))
                    self.assertIn("not a regular file", out)
                    self.assertNotIn("private", json.dumps(out))
        self.assertEqual((self.outside / "note.txt").read_text(), "private")

    def test_a_failed_edit_leaves_nothing_behind(self) -> None:
        path = self.root / "a.txt"
        path.write_text("one")
        with mock.patch.object(safe_files.os, "replace", side_effect=OSError("disk full")), self.assertRaises(OSError):
            replace_bytes(self.root, path, b"one", b"two")
        self.assertEqual([item.name for item in self.root.iterdir()], ["a.txt"])


if __name__ == "__main__":
    unittest.main()
