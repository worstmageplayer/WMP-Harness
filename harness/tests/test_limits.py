import asyncio
import io
import os
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_sandbox import SandboxTestBase, _can_run_live_bwrap

from app import database, file_extract
from app.capped import TooMuchOutput, run_capped
from app.sandbox import bwrap, runner

PRINT_LIMITS = """
import resource, os
print(resource.getrlimit(resource.RLIMIT_DATA)[0], resource.getrlimit(resource.RLIMIT_NPROC)[0])
stat = os.statvfs("/tmp")
print(stat.f_blocks * stat.f_frsize)
print(sorted(os.environ))
"""


class CappedOutputTests(unittest.TestCase):
    def _run(self, code: str, **options) -> subprocess.CompletedProcess[bytes]:
        return run_capped([sys.executable, "-c", code], limit=1000, timeout=20.0, **options)

    def test_short_output_is_kept(self) -> None:
        res = self._run("import sys; print('a'); print('b', file=sys.stderr); sys.exit(3)")
        self.assertEqual((res.returncode, res.stdout, res.stderr), (3, b"a\n", b"b\n"))

    def test_long_output_is_refused_or_clipped(self) -> None:
        with self.assertRaises(TooMuchOutput):
            self._run("print('x' * 5000)")
        res = self._run("print('x' * 5000)", clip=True)
        self.assertEqual((res.returncode, res.stdout), (0, b"x" * 1000))

    def test_slow_commands_time_out(self) -> None:
        with self.assertRaises(subprocess.TimeoutExpired):
            run_capped([sys.executable, "-c", "import time; time.sleep(20)"], limit=1000, timeout=0.3)


class SandboxLimitTests(SandboxTestBase):
    def setUp(self) -> None:
        super().setUp()
        if not _can_run_live_bwrap():
            self.skipTest("bwrap can't run here")

    def test_commands_run_with_limits(self) -> None:
        out = asyncio.run(runner.run_python_sandboxed(PRINT_LIMITS, workspace_dir=self.root / "ws"))
        self.assertEqual(out["exit_code"], 0, out)
        limits, tmp_size, env = out["stdout"].strip().split("\n")
        self.assertEqual(limits.split()[0], str(bwrap._memory_bytes()))
        if bwrap._counts_processes_per_sandbox():
            self.assertEqual(limits.split()[1], str(bwrap.MAX_PROCESSES))
        if bwrap._tmp_size_args():
            self.assertEqual(int(tmp_size), bwrap.MAX_TMP_BYTES)
        self.assertNotIn("XDG_RUNTIME_DIR", env)

    def test_a_command_that_fills_the_disk_is_stopped(self) -> None:
        code = "import time\nopen('big', 'wb').write(b'x' * 3_000_000)\ntime.sleep(20)"
        with (
            mock.patch.object(runner, "WORKSPACE_DISK_MB", 1),
            mock.patch.object(runner, "EXTRA_DISK_BYTES", 0),
            mock.patch.object(runner, "DISK_CHECK_SECONDS", 0.1),
            self.assertRaisesRegex(OSError, "too much to the disk"),
        ):
            asyncio.run(runner.run_python_sandboxed(code, workspace_dir=self.root / "ws"))


class ScopeTests(unittest.TestCase):
    def test_the_scope_is_used_only_when_it_works(self) -> None:
        with mock.patch.object(bwrap, "_has_scopes", return_value=False):
            self.assertEqual(bwrap.in_scope(["true"]), (["true"], {}))
        with mock.patch.object(bwrap, "_has_scopes", return_value=True):
            argv, _ = bwrap.in_scope(["true"])
        self.assertEqual((argv[:3], argv[-2:]), (["systemd-run", "--user", "--scope"], ["--", "true"]))
        self.assertIn(f"--property=TasksMax={bwrap.MAX_PROCESSES}", argv)


class DocumentTests(unittest.TestCase):
    def test_a_document_that_unpacks_too_large_is_refused(self) -> None:
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("word/document.xml", b"<a>" + b" " * 5000 + b"</a>")
        with mock.patch.object(file_extract, "MAX_UNPACKED_BYTES", 1000), self.assertRaisesRegex(ValueError, "larger than"):
            file_extract.extract_text_from_bytes("a.docx", data.getvalue())


class PrivateDataTests(unittest.TestCase):
    def test_the_data_folder_is_made_private(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir(mode=0o755)
            os.chmod(data, 0o755)
            with (
                mock.patch.object(database, "DATA_DIR", data),
                mock.patch.object(database, "WORKSPACE_DIR", data / "workspace"),
                mock.patch.object(database, "DB_PATH", data / "harness.db"),
            ):
                asyncio.run(database.init_db())
            self.assertEqual(stat.S_IMODE(data.stat().st_mode), 0o700)


if __name__ == "__main__":
    unittest.main()
