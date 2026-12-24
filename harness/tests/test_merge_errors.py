import os
import unittest
from pathlib import Path
from unittest import mock

from test_sandbox import SandboxTestBase, _can_run_live_bwrap, _git, _init_repo

from app import sandbox


@unittest.skipUnless(_can_run_live_bwrap(), "needs a working bwrap")
class MergeErrorTests(SandboxTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.repo = _init_repo(self.root / "projects" / "app", files={"app.py": "val = 1\n"})
        sandbox.save_policy({"allowed_dirs": [str(self.repo.parent)]})
        made = sandbox.setup_workbench(str(self.repo), "task")
        self.name = made["repo_name"]
        self._commit(Path(made["workbench_path"]), "one.txt", "1\n")
        self.home = self.root / "home"
        self.home.mkdir()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "XDG_"))}
        patch = mock.patch.dict(os.environ, {**env, "HOME": str(self.home)}, clear=True)
        patch.start()
        self.addCleanup(patch.stop)

    def _commit(self, repo: Path, name: str, content: str) -> None:
        (repo / name).write_text(content, encoding="utf-8")
        _git(repo, "add", name)
        _git(repo, "commit", "-m", f"add {name}")

    def _forget_identity(self) -> None:
        self._commit(self.repo, "two.txt", "2\n")
        for key in ("user.name", "user.email"):
            _git(self.repo, "config", "--unset", key)

    def test_merge_uses_the_name_from_the_global_git_config(self) -> None:
        self._forget_identity()
        (self.home / ".gitconfig").write_text("[user]\n\tname = Sam\n\temail = sam@example.com\n", encoding="utf-8")
        merged = sandbox.merge_handoff(self.name, confirm=True)
        self.assertTrue(merged["merged"], merged)
        self.assertEqual(_git(self.repo, "log", "-1", "--format=%an %ce"), "Sam sam@example.com")

    def test_name_set_in_the_repo_wins(self) -> None:
        self._commit(self.repo, "two.txt", "2\n")
        _git(self.repo, "config", "user.name", "Repo Name")
        (self.home / ".gitconfig").write_text("[user]\n\tname = Sam\n\temail = sam@example.com\n", encoding="utf-8")
        self.assertTrue(sandbox.merge_handoff(self.name, confirm=True)["merged"])
        self.assertEqual(_git(self.repo, "log", "-1", "--format=%an"), "Repo Name")

    def test_failed_merge_without_conflicts_is_not_called_a_conflict(self) -> None:
        head = _git(self.repo, "rev-parse", "HEAD")
        (self.repo / "one.txt").write_text("mine\n", encoding="utf-8")
        res = sandbox.merge_handoff(self.name, confirm=True, allow_dirty=True)
        self.assertEqual((res["merged"], res["conflict"], res["status_code"]), (False, False, 409))
        self.assertIn("one.txt", res["output"])
        self.assertEqual(_git(self.repo, "rev-parse", "HEAD"), head)
        self.assertEqual((self.repo / "one.txt").read_text(encoding="utf-8"), "mine\n")


if __name__ == "__main__":
    unittest.main()
