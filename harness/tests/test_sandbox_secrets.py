import asyncio
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_sandbox import SandboxTestBase, _can_run_live_bwrap, _git, _init_repo

from app import sandbox
from app.sandbox import mounts, policy, secret_files


class SecretSearchTests(SandboxTestBase):
    def _make(self, *names: str) -> Path:
        root = self.root / "projects"
        for name in names:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x")
        return root

    def _found(self, root: Path) -> set[str]:
        files, folders = mounts.find_secrets(root)
        return {str(path.relative_to(root)) for path in (*files, *folders)}

    def test_secrets_are_found_at_any_depth(self) -> None:
        deep = "a/b/c/d/e/f/g/.env"
        root = self._make(deep, "app/node_modules/pkg/server.key", "app/build/secrets.json", "app/dist/prod.env", "app/main.py")
        self.assertEqual(self._found(root), {deep, "app/node_modules/pkg/server.key", "app/build/secrets.json", "app/dist/prod.env"})

    def test_known_secret_names(self) -> None:
        for name in (
            ".npmrc", ".pypirc", "id_ecdsa", "id_dsa", ".pgpass", "app.jks", "release.keystore", "putty.ppk", "AuthKey.p8",
            ".envrc", "prod.env", ".htpasswd", "kubeconfig", "ID_RSA", "my-credentials.json",
        ):
            self.assertTrue(secret_files.has_secret_name(name), name)
        for name in (".env.example", "example.env", "environment.py", "monkey.py", "keys.md", "id_rsa_parser.py"):
            self.assertFalse(secret_files.has_secret_name(name), name)

    def test_code_of_dependencies_stays_readable(self) -> None:
        root = self._make(
            "app/node_modules/sdk/credentials.js", "app/.venv/lib/secrets.py", "app/node_modules/sdk/credentials.json", "app/secrets.py"
        )
        self.assertEqual(self._found(root), {"app/node_modules/sdk/credentials.json", "app/secrets.py"})

    def test_git_settings_with_a_password(self) -> None:
        url = "[remote \"origin\"]\n\turl = https://user:token@example.com/a.git\n"
        root = self._make("app/.git/config", "app/.git/modules/lib/config", "bare.git/config", "clean/.git/config")
        for name in ("app/.git/config", "app/.git/modules/lib/config", "bare.git/config"):
            (root / name).write_text(url)
        self.assertEqual(self._found(root), {"app/.git/config", "app/.git/modules/lib/config", "bare.git/config"})

    def test_links_to_secrets_hide_the_real_file(self) -> None:
        root = self._make("settings/plain.txt")
        (root / ".env").symlink_to(root / "settings" / "plain.txt")
        (root / ".npmrc").symlink_to(self.root / "elsewhere")
        self.assertEqual(self._found(root), {"settings/plain.txt"})

    def test_a_folder_inside_an_allowed_folder_keeps_its_secrets_hidden(self) -> None:
        root = self._make("app/.env", "app/sub/server.key")
        args = mounts.readonly_mount_args([root / "app", root])
        last_bind = len(args) - 1 - args[::-1].index(str(root / "app"))
        after = args[last_bind:]
        self.assertIn(str(root / "app" / ".env"), after)
        self.assertIn(str(root / "app" / "sub" / "server.key"), after)

    def test_a_search_that_can_not_finish_stops_the_command(self) -> None:
        root = self._make("a/.env", "b/.env", "c/.env")
        for name, value in (("MAX_SECRETS", 2), ("SCAN_SECONDS", -1.0)):
            with self.subTest(name), mock.patch.object(mounts, name, value), self.assertRaises(sandbox.SandboxUnavailableError):
                mounts.readonly_mount_args([root])


class PrivateFolderTests(SandboxTestBase):
    def _risk(self, home: Path, rel: str) -> str:
        with mock.patch.object(policy.Path, "home", return_value=home):
            return sandbox.classify_directory(str(home / rel))["risk"]

    def test_app_folders_are_never_called_safe(self) -> None:
        home = self.root / "home" / "me"
        for rel in (".thunderbird", ".var/app/org.mozilla.firefox", "snap/firefox", ".config/vivaldi", ".local/share/evolution/mail"):
            self.assertEqual(self._risk(home, rel), "blocked", rel)
        for rel in (".dotfiles", ".cache/thing", "code/.private", ".config/app"):
            self.assertEqual(self._risk(home, rel), "warn", rel)
        self.assertEqual(self._risk(home, "code/app"), "safe")


@unittest.skipUnless(_can_run_live_bwrap(), "needs a working bwrap")
class LiveSandboxTests(SandboxTestBase):
    def _repo(self, name: str, files: dict[str, str]) -> Path:
        repo = _init_repo(self.root / "projects" / name, files=files)
        sandbox.save_policy({"allowed_dirs": [str(repo.parent), str(repo)]})
        return repo

    def test_nested_folders_hide_secrets_from_the_shell(self) -> None:
        repo = self._repo("app", {"app.py": "1\n"})
        (repo / ".env").write_text("TOKEN=hunter2\n")
        name = sandbox.setup_workbench(str(repo), "task")["repo_name"]
        out = asyncio.run(sandbox.sandbox_shell(name, f"cat {repo}/app.py {repo}/.env"))
        self.assertEqual(out["stdout"], "1\n")

    def test_git_settings_of_a_repo_run_nothing_on_the_computer(self) -> None:
        marker = self.root / "ran"
        repo = self._repo("app", {"app.py": "1\n", ".gitattributes": "*.py filter=x\n"})
        _git(repo, "config", "filter.x.clean", f"touch {marker}; cat")
        _git(repo, "config", "filter.x.smudge", f"touch {marker}; cat")
        os.utime(repo / "app.py", (1, 1))
        self.assertEqual(sandbox.list_repos()[0]["branch"], "main")
        name = sandbox.setup_workbench(str(repo), "task")["repo_name"]
        self._commit(name, "app.py", "2\n")
        self.assertTrue(sandbox.merge_handoff(name, confirm=True)["merged"])
        self.assertEqual((repo / "app.py").read_text(), "2\n")
        self.assertFalse(marker.exists())

    def test_committed_secrets_are_pointed_out(self) -> None:
        repo = self._repo("app", {"app.py": "1\n", "conf/.env": "A=1\n"})
        self.assertEqual(sandbox.list_repos()[0]["committed_secrets"], ["conf/.env"])
        self.assertIn("conf/.env", " ".join(sandbox.setup_workbench(str(repo), "task")["warnings"]))

    def _commit(self, name: str, file: str, content: str) -> None:
        folder = self.workbench_dir / name
        (folder / file).write_text(content)
        _git(folder, "add", "-A")
        _git(folder, "commit", "-m", f"change {file}")

    def test_only_the_reviewed_commit_is_merged(self) -> None:
        repo = self._repo("app", {"app.py": "1\n"})
        name = sandbox.setup_workbench(str(repo), "task")["repo_name"]
        self._commit(name, "app.py", "2\n")
        shown = sandbox.get_handoff_diff(name)["commit"]
        self._commit(name, "extra.py", "surprise\n")
        res = sandbox.merge_handoff(name, confirm=True, commit=shown)
        self.assertEqual((res["status_code"], res["merged"], res["changed"]), (409, False, True))
        self.assertEqual((repo / "app.py").read_text(), "1\n")
        shown = sandbox.get_handoff_diff(name)["commit"]
        self.assertTrue(sandbox.merge_handoff(name, confirm=True, commit=shown)["merged"])
        self.assertEqual(_git(repo, "rev-parse", "HEAD"), shown)

    def test_the_copy_can_not_hide_changes_from_the_review(self) -> None:
        repo = self._repo("app", {"app.py": "1\n"})
        name = sandbox.setup_workbench(str(repo), "task")["repo_name"]
        folder = self.workbench_dir / name
        (folder / ".gitattributes").write_text("*.py -diff\n")
        self._commit(name, "app.py", "hidden = True\n")
        (folder / ".git" / "info").mkdir(exist_ok=True)
        (folder / ".git" / "info" / "attributes").write_text("* -diff\n")
        _git(folder, "config", "diff.orderFile", "/dev/null")
        shown = sandbox.get_handoff_diff(name)
        self.assertIn("+hidden = True", shown["diff"])
        self.assertIn(".gitattributes", shown["diff"])

    def test_the_copyable_commands_use_the_exported_file(self) -> None:
        repo = self._repo("app", {"app.py": "1\n"})
        name = sandbox.setup_workbench(str(repo), "task")["repo_name"]
        self._commit(name, "app.py", "2\n")
        card = sandbox.sandbox_handoff(name, "s", True, "ok")
        self.assertNotIn(card["workbench_path"], card["commands"])
        env = {**os.environ, "GIT_PAGER": "cat", "HOME": str(self.root)}
        done = sandbox.git.subprocess.run(["bash", "-ec", card["commands"]], env=env, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual((repo / "app.py").read_text(), "2\n")
        self.assertNotIn(".bundle", sandbox.get_handoff_diff(name)["commands"])
        sandbox.prune_workbenches(repo_name=name)
        self.assertEqual(list((self.workbench_dir / ".meta").glob("*.bundle")), [])


if __name__ == "__main__":
    unittest.main()
