import asyncio
import os
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from test_sandbox import SandboxTestBase, _can_run_live_bwrap, _git, _init_repo

from app import sandbox

HOOKS = (
    "post-checkout",
    "post-index-change",
    "post-merge",
    "pre-merge-commit",
    "prepare-commit-msg",
    "reference-transaction",
)


class HostGitTests(SandboxTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.marker = self.root / "ran-on-host"
        self.script = f"#!/bin/sh\necho ran >> '{self.marker}'\nexit 1\n"

    def _allow(self, repo: Path) -> None:
        sandbox.save_policy({"allowed_dirs": [str(repo.parent)]})

    def _source(self, name: str = "app", files: dict[str, str] | None = None) -> Path:
        repo = _init_repo(self.root / "projects" / name, files=files or {"app.py": "val = 1\n"})
        self._allow(repo)
        return repo

    def _program(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.script, encoding="utf-8")
        path.chmod(0o755)
        return path


class SourceRepoGitTests(HostGitTests):
    def test_gitconfig_file_inside_repo_is_not_loaded(self) -> None:
        repo = self._source()
        prog = self._program(self.root / "prog")
        (repo / ".gitconfig").write_text(f"[core]\n\tfsmonitor = {prog}\n", encoding="utf-8")
        self.assertEqual(len(sandbox.list_repos()), 1)
        self.assertFalse(self.marker.exists())

    def test_tracked_hooks_folder_does_not_run(self) -> None:
        repo = self._source()
        _git(repo, "config", "core.hooksPath", ".githooks")
        self._program(repo / ".githooks" / "post-index-change")
        os.utime(repo / "app.py", (1, 1))
        self.assertEqual(len(sandbox.list_repos()), 1)
        self.assertFalse(self.marker.exists())

    def test_bare_repo_hidden_in_files_is_refused(self) -> None:
        repo = self._source()
        prog = self._program(self.root / "prog")
        hidden = repo / "fixtures"
        subprocess.run(["git", "init", "--bare", str(hidden)], check=True, capture_output=True)
        (hidden / "config").write_text(
            f"[core]\n\trepositoryformatversion = 0\n\tworktree = {hidden}\n\tfsmonitor = {prog}\n",
            encoding="utf-8",
        )
        (hidden / "HEAD").write_text(_git(repo, "rev-parse", "HEAD") + "\n", encoding="utf-8")
        with mock.patch.object(sandbox.clone, "require_bwrap", return_value="bwrap"):
            with self.assertRaises(ValueError):
                sandbox.setup_workbench(str(hidden), "task")
        self.assertFalse(self.marker.exists())


@unittest.skipUnless(_can_run_live_bwrap(), "needs a working bwrap")
class WorkbenchGitTests(HostGitTests):
    def _setup(self, repo: Path) -> tuple[str, Path]:
        res = sandbox.setup_workbench(str(repo), "task")
        self.assertEqual(res["status"], "ready", res)
        return res["repo_name"], Path(res["workbench_path"])

    def _commit(self, wb: Path, name: str, content: str) -> None:
        (wb / name).write_text(content, encoding="utf-8")
        _git(wb, "add", name)
        _git(wb, "commit", "-m", f"feat: {name}")

    def _plant(self, wb: Path) -> None:
        prog = self._program(wb / ".git" / "prog")
        for hook in HOOKS:
            self._program(wb / ".git" / "hooks" / hook)
        (wb / ".git" / "info").mkdir(exist_ok=True)
        (wb / ".git" / "info" / "attributes").write_text("* filter=x diff=x merge=x\n", encoding="utf-8")
        (wb / ".git" / "extra").write_text(
            f"[core]\n\tfsmonitor = {prog}\n\tsshCommand = {prog}\n"
            f'[filter "x"]\n\tclean = {prog}\n\tsmudge = {prog}\n'
            f'[diff]\n\texternal = {prog}\n[diff "x"]\n\ttextconv = {prog}\n'
            f'[merge "x"]\n\tdriver = {prog}\n'
            f'[remote "origin"]\n\tuploadpack = {prog}\n',
            encoding="utf-8",
        )
        with (wb / ".git" / "config").open("a", encoding="utf-8") as fh:
            fh.write("[include]\n\tpath = extra\n")
        (wb / ".gitconfig").write_text(f"[core]\n\tfsmonitor = {prog}\n", encoding="utf-8")
        for item in wb.iterdir():
            if item.is_file():
                os.utime(item, (1, 1))

    def _call(self, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (sandbox.SandboxError, FileNotFoundError, ValueError):
            return None

    def test_planted_programs_never_run_on_host(self) -> None:
        operations = {
            "status": lambda name, repo: sandbox.get_sandbox_status(),
            "handoff": lambda name, repo: sandbox.sandbox_handoff(name, "s", True, "ok"),
            "diff": lambda name, repo: sandbox.get_handoff_diff(name),
            "merge": lambda name, repo: sandbox.merge_handoff(name, confirm=True),
            "resume": lambda name, repo: sandbox.setup_workbench(str(repo), "task"),
            "switch": lambda name, repo: sandbox.setup_workbench(str(repo), "other"),
        }
        for label, operation in operations.items():
            with self.subTest(label):
                repo = self._source(f"app-{label}")
                name, wb = self._setup(repo)
                self._commit(wb, "app.py", "val = 2\n")
                (repo / "new.txt").write_text("upstream\n", encoding="utf-8")
                _git(repo, "add", "new.txt")
                _git(repo, "commit", "-m", "upstream")
                self._plant(wb)
                self._call(operation, name, repo)
                self.assertFalse(self.marker.exists())
                self.marker.unlink(missing_ok=True)

    def test_program_planted_through_the_shell_tool(self) -> None:
        name, wb = self._setup(self._source())
        out = asyncio.run(
            sandbox.sandbox_shell(
                name,
                f"printf '#!/bin/sh\\necho ran >> {self.marker}\\n' > .git/prog && chmod +x .git/prog"
                " && git config core.fsmonitor .git/prog",
            )
        )
        self.assertEqual(out["exit_code"], 0, out)
        sandbox.get_sandbox_status()
        self.assertFalse(self.marker.exists())

    def test_git_link_to_source_repo_cannot_change_it(self) -> None:
        repo = self._source()
        name, wb = self._setup(repo)
        before = (repo / ".git" / "config").read_text(encoding="utf-8")
        (wb / ".git").rename(wb / "old")
        (wb / ".git").write_text(f"gitdir: {repo / '.git'}\n", encoding="utf-8")
        self._call(sandbox.get_handoff_diff, name)
        self._call(sandbox.setup_workbench, str(repo), "task")
        self.assertEqual((repo / ".git" / "config").read_text(encoding="utf-8"), before)

    def _shared(self, wb: Path) -> list[Path]:
        return [p for p in wb.rglob("*") if p.is_file() and p.stat().st_nlink > 1]

    def test_new_workbench_shares_no_files_with_source(self) -> None:
        _, wb = self._setup(self._source())
        self.assertEqual(self._shared(wb), [])

    def _old_workbench(self) -> Path:
        repo = self._source()
        wb = self.workbench_dir / "app"
        wb.parent.mkdir(parents=True)
        subprocess.run(["git", "clone", "--local", str(repo), str(wb)], check=True, capture_output=True)
        sandbox.meta.save_meta("app", str(repo), "main", "main")
        self.assertTrue(self._shared(wb))
        return wb

    def test_old_workbench_is_separated_before_git_runs(self) -> None:
        wb = self._old_workbench()
        self.assertEqual(sandbox.git.git_run(wb, "status", "--porcelain").returncode, 0)
        self.assertEqual(self._shared(wb), [])

    def test_old_workbench_is_separated_before_the_shell_runs(self) -> None:
        wb = self._old_workbench()
        out = asyncio.run(sandbox.sandbox_shell("app", "git fsck && git status --porcelain"))
        self.assertEqual(out["exit_code"], 0, out)
        self.assertEqual(out["stdout"].strip(), "")
        self.assertEqual(self._shared(wb), [])
        self.assertTrue(sandbox.meta.load_meta("app")["own_files"])

    def _round_trip(self, repo: Path) -> None:
        name, wb = self._setup(repo)
        self._commit(wb, "one.txt", "1\n")
        (repo / "up.txt").write_text("up\n", encoding="utf-8")
        _git(repo, "add", "up.txt")
        _git(repo, "commit", "-m", "upstream")
        self.assertEqual(sandbox.setup_workbench(str(repo), "task")["synced_commits"], 1)
        self.assertTrue((wb / "up.txt").is_file())
        self.assertIn("+1", sandbox.get_handoff_diff(name)["diff"])
        merged = sandbox.merge_handoff(name, confirm=True)
        self.assertTrue(merged["merged"], merged)
        self.assertEqual((repo / "one.txt").read_text(encoding="utf-8"), "1\n")
        self.assertTrue(sandbox.merge_handoff(name, confirm=True)["merged"])
        self.assertEqual(_git(repo, "status", "--porcelain"), "")
        _git(repo, "fsck")

    def test_round_trip(self) -> None:
        self._round_trip(self._source())

    def test_round_trip_with_token_in_remote_url(self) -> None:
        repo = self._source()
        _git(repo, "remote", "add", "origin", "https://user:tok@example.com/a.git")
        self._round_trip(repo)

    def test_round_trip_from_linked_worktree(self) -> None:
        main = self._source("main-copy")
        linked = self.root / "linked" / "app"
        linked.parent.mkdir()
        _git(main, "worktree", "add", "-b", "side", str(linked))
        self._allow(linked)
        self._round_trip(linked)

    def test_round_trip_from_shallow_source(self) -> None:
        full = self._source("full")
        for i in range(3):
            self._commit(full, "app.py", f"val = {i + 5}\n")
        shallow = self.root / "shallow" / "app"
        subprocess.run(
            ["git", "clone", "--depth", "1", f"file://{full}", str(shallow)], check=True, capture_output=True
        )
        _git(shallow, "config", "user.name", "T")
        _git(shallow, "config", "user.email", "t@example.com")
        self._allow(shallow)
        self._round_trip(shallow)

    def test_merge_after_source_history_was_rewritten(self) -> None:
        repo = self._source()
        self._commit(repo, "b.txt", "b\n")
        name, wb = self._setup(repo)
        self._commit(wb, "one.txt", "1\n")
        _git(repo, "commit", "--amend", "-m", "reworded")
        _git(repo, "reflog", "expire", "--expire=now", "--all")
        merged = sandbox.merge_handoff(name, confirm=True)
        self.assertTrue(merged["merged"], merged)
        self.assertTrue((repo / "one.txt").is_file())

    def test_diverged_merge_keeps_a_readable_message(self) -> None:
        repo = self._source()
        name, wb = self._setup(repo)
        self._commit(wb, "one.txt", "1\n")
        self._commit(repo, "two.txt", "2\n")
        self.assertTrue(sandbox.merge_handoff(name, confirm=True)["merged"])
        self.assertEqual(_git(repo, "log", "-1", "--format=%s"), f"Merge branch 'wmp/task' of {wb}")

    def test_missing_bwrap_never_falls_back_to_plain_git(self) -> None:
        repo = self._source()
        name, wb = self._setup(repo)
        self._plant(wb)
        with mock.patch.object(sandbox.bwrap.shutil, "which", return_value=None):
            self.assertEqual(sandbox.get_sandbox_summary()["workbench_count"], 1)
            for call in (
                lambda: sandbox.get_handoff_diff(name),
                lambda: sandbox.merge_handoff(name, confirm=True),
                lambda: sandbox.setup_workbench(str(repo), "task"),
            ):
                with self.assertRaises(sandbox.SandboxUnavailableError):
                    call()
        self.assertFalse(self.marker.exists())


if __name__ == "__main__":
    unittest.main()
