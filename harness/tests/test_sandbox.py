import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

HARNESS_DIR = Path(__file__).resolve().parents[1]
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from fastapi.testclient import TestClient

from app import config, database, sandbox, tools
from app.main import app


def _git(repo: Path, *args: str) -> str:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(repo.parent),
        "GIT_AUTHOR_NAME": "Test User",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test User",
        "GIT_COMMITTER_EMAIL": "test@example.com",
        "GIT_TERMINAL_PROMPT": "0",
    }
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    return res.stdout.strip()


def _init_repo(repo_dir: Path, branch: str = "main", files: dict[str, str] | None = None) -> Path:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", branch, str(repo_dir)], check=True, capture_output=True, text=True)
    _git(repo_dir, "config", "user.name", "Test User")
    _git(repo_dir, "config", "user.email", "test@example.com")
    _git(repo_dir, "config", "commit.gpgsign", "false")
    if files is not None:
        for rel, content in files.items():
            fp = repo_dir / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(content, encoding="utf-8")
        _git(repo_dir, "add", "-A")
        _git(repo_dir, "commit", "-m", "chore: initial commit")
    return repo_dir


def _can_run_live_bwrap() -> bool:
    bwrap_bin = shutil.which("bwrap")
    if not bwrap_bin:
        return False
    true_bin = "/bin/true" if Path("/bin/true").exists() else "/usr/bin/true"
    cmd = [
        bwrap_bin,
        "--unshare-all",
        "--new-session",
        "--die-with-parent",
        "--clearenv",
        *sandbox.bwrap.rootfs_mount_args(),
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
        "--",
        true_bin,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    return res.returncode == 0


class SandboxTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(prefix="wmp_sbx_")
        self.root = Path(self._tmpdir.name).resolve()
        self.data_dir = self.root / "harness_data"
        self.workspace_dir = self.data_dir / "workspace"
        self.workbench_dir = self.data_dir / "workbench"
        self.policy_path = self.data_dir / "sandbox_policy.json"
        self.data_dir.mkdir(parents=True, exist_ok=True)

        self.patchers = [
            mock.patch.object(config, "DATA_DIR", self.data_dir),
            mock.patch.object(config, "WORKSPACE_DIR", self.workspace_dir),
            mock.patch.object(config, "WORKBENCH_DIR", self.workbench_dir),
            mock.patch.object(config, "SANDBOX_POLICY_PATH", self.policy_path),
            mock.patch.object(config, "DB_PATH", self.data_dir / "harness.db"),
            mock.patch.object(database, "DATA_DIR", self.data_dir),
            mock.patch.object(database, "WORKSPACE_DIR", self.workspace_dir),
            mock.patch.object(database, "DB_PATH", self.data_dir / "harness.db"),
            mock.patch.object(tools, "WORKSPACE_DIR", self.workspace_dir),
        ]
        for p in self.patchers:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self.patchers):
            p.stop()
        self._tmpdir.cleanup()


class WhitelistAndClassificationTests(SandboxTestBase):
    def test_blocked_warn_safe_classification(self) -> None:
        home = Path.home().resolve()
        safe_proj = self.root / "projects" / "my-app"
        safe_proj.mkdir(parents=True)

        for blocked in ("/", "/etc", "/etc/ssh", "/var", "/usr", "/proc", "/root"):
            res = sandbox.classify_directory(blocked)
            self.assertEqual(res["risk"], "blocked", blocked)
            self.assertFalse(res["allowed"], blocked)

        for sens in (".ssh", ".gnupg", ".aws", ".kube", ".local/share/keyrings", ".config/gh", ".docker"):
            res = sandbox.classify_directory(str(home / sens))
            self.assertEqual(res["risk"], "blocked", sens)
            self.assertFalse(res["allowed"], sens)

        for internal in (
            self.data_dir,
            self.workbench_dir,
            config.PROJECT_ROOT / ".git",
            config.PROJECT_ROOT / ".env",
        ):
            res = sandbox.classify_directory(str(internal))
            self.assertEqual(res["risk"], "blocked", str(internal))
            self.assertFalse(res["allowed"], str(internal))

        # Warn tiers
        self.assertEqual(sandbox.classify_directory(str(home))["risk"], "warn")
        self.assertEqual(sandbox.classify_directory(str(home / "Documents"))["risk"], "warn")
        self.assertEqual(sandbox.classify_directory(str(home / "Downloads"))["risk"], "warn")
        self.assertEqual(sandbox.classify_directory(str(home / ".config"))["risk"], "warn")
        self.assertEqual(sandbox.classify_directory(str(config.PROJECT_ROOT))["risk"], "warn")

        # Directory directly containing .ssh -> warn
        parent_with_ssh = self.root / "custom_home"
        (parent_with_ssh / ".ssh").mkdir(parents=True)
        res_ssh_parent = sandbox.classify_directory(str(parent_with_ssh))
        self.assertEqual(res_ssh_parent["risk"], "warn")
        self.assertTrue(res_ssh_parent["allowed"])

        # Safe project dir
        res_safe = sandbox.classify_directory(str(safe_proj))
        self.assertEqual(res_safe["risk"], "safe")
        self.assertTrue(res_safe["allowed"])
        self.assertTrue(res_safe["exists"])

    def test_whitelist_http_403_409_200_and_delete(self) -> None:
        safe_proj = self.root / "projects" / "app"
        safe_proj.mkdir(parents=True)
        warn_dir = self.root / "broad_dir"
        (warn_dir / ".gnupg").mkdir(parents=True)

        with mock.patch("app.main.ensure_api_key"), TestClient(app, base_url="http://127.0.0.1") as client:
            # Check endpoint does not mutate
            chk = client.post("/api/sandbox/whitelist/check", json={"path": str(safe_proj)})
            self.assertEqual(chk.status_code, 200)
            self.assertEqual(chk.json()["risk"], "safe")
            self.assertEqual(sandbox.load_policy()["allowed_dirs"], [])

            # Blocked -> 403
            r_blk = client.post("/api/sandbox/whitelist", json={"path": "/etc"})
            self.assertEqual(r_blk.status_code, 403)
            self.assertEqual(r_blk.json()["risk"], "blocked")

            # Warn without confirmation -> 409
            r_warn = client.post("/api/sandbox/whitelist", json={"path": str(warn_dir), "confirm_risky": False})
            self.assertEqual(r_warn.status_code, 409)
            self.assertTrue(r_warn.json()["requires_confirm"])
            self.assertEqual(sandbox.load_policy()["allowed_dirs"], [])

            # Warn with confirm_risky=True -> 200
            r_warn_ok = client.post("/api/sandbox/whitelist", json={"path": str(warn_dir), "confirm_risky": True})
            self.assertEqual(r_warn_ok.status_code, 200)

            # Safe -> 200
            r_safe = client.post("/api/sandbox/whitelist", json={"path": str(safe_proj)})
            self.assertEqual(r_safe.status_code, 200)
            allowed_paths = [d["path"] for d in r_safe.json()["allowed_dirs"]]
            self.assertIn(str(safe_proj), allowed_paths)
            self.assertIn(str(warn_dir), allowed_paths)

            # DELETE ?path=...
            r_del = client.delete("/api/sandbox/whitelist", params={"path": str(warn_dir)})
            self.assertEqual(r_del.status_code, 200)
            remaining = [d["path"] for d in r_del.json()["allowed_dirs"]]
            self.assertNotIn(str(warn_dir), remaining)
            self.assertIn(str(safe_proj), remaining)

            # DELETE missing -> 404
            r_del_404 = client.delete("/api/sandbox/whitelist", params={"path": str(warn_dir)})
            self.assertEqual(r_del_404.status_code, 404)


class SecretMaskingAndPathGuardTests(SandboxTestBase):
    def test_secret_patterns_and_env_examples(self) -> None:
        proj = self.root / "projects" / "demo"
        proj.mkdir(parents=True)
        (proj / ".env").write_text("SECRET=123\n", encoding="utf-8")
        (proj / ".env.local").write_text("TOKEN=abc\n", encoding="utf-8")
        (proj / ".env.production").write_text("KEY=xyz\n", encoding="utf-8")
        (proj / ".env.example").write_text("KEY=placeholder\n", encoding="utf-8")
        (proj / ".env.sample").write_text("KEY=sample\n", encoding="utf-8")
        (proj / ".env.template").write_text("KEY=tmpl\n", encoding="utf-8")
        (proj / "server.pem").write_text("PEM", encoding="utf-8")
        (proj / "id_rsa").write_text("RSA", encoding="utf-8")
        (proj / "id_ed25519").write_text("ED", encoding="utf-8")
        (proj / "client_secret.json").write_text("{}", encoding="utf-8")
        (proj / "app.py").write_text("print('ok')\n", encoding="utf-8")
        (proj / ".git").mkdir()
        (proj / ".git" / "config").write_text(
            '[remote "origin"]\n\turl = https://user:ghp_secret@github.com/org/repo.git\n',
            encoding="utf-8",
        )

        sandbox.save_policy({"allowed_dirs": [str(proj)], "max_workbench_mb": 2048, "prune_days": 3})

        for secret_name in (
            ".env",
            ".env.local",
            ".env.production",
            "server.pem",
            "id_rsa",
            "id_ed25519",
            "client_secret.json",
        ):
            with self.assertRaises(sandbox.SandboxPolicyError, msg=secret_name):
                sandbox.sandbox_read_file(str(proj / secret_name))

        with self.assertRaises(sandbox.SandboxPolicyError):
            sandbox.sandbox_read_file(str(proj / ".git" / "config"))

        # Harmless templates and code files remain readable
        for ok_name in (".env.example", ".env.sample", ".env.template", "app.py"):
            res = sandbox.sandbox_read_file(str(proj / ok_name))
            self.assertIn("content", res)

        # sandbox_list_files hides secrets and .git
        listed = sandbox.sandbox_list_files(str(proj))
        names = {e["path"] for e in listed["entries"]}
        self.assertIn("app.py", names)
        self.assertIn(".env.example", names)
        self.assertNotIn(".env", names)
        self.assertNotIn("server.pem", names)
        self.assertNotIn("id_rsa", names)
        self.assertNotIn(".git", names)

    def test_symlink_escape_and_write_boundaries(self) -> None:
        proj = self.root / "projects" / "demo"
        proj.mkdir(parents=True)
        outside = self.root / "outside_secret.txt"
        outside.write_text("TOP_SECRET", encoding="utf-8")

        # Prefix collision directory (sibling named demo2)
        sibling = self.root / "projects" / "demo2"
        sibling.mkdir(parents=True)
        (sibling / "notes.txt").write_text("not allowed", encoding="utf-8")

        sandbox.save_policy({"allowed_dirs": [str(proj)], "max_workbench_mb": 2048, "prune_days": 3})

        # Unwhitelisted sibling fails prefix collision test
        with self.assertRaises(sandbox.SandboxPolicyError):
            sandbox.sandbox_read_file(str(sibling / "notes.txt"))

        wb_repo = self.workbench_dir / "demo"
        wb_repo.mkdir(parents=True)
        (self.workbench_dir / ".meta").mkdir(parents=True)

        # Symlinks inside workbench pointing outside (existing & dangling)
        os.symlink(outside, wb_repo / "escape_read.txt")
        os.symlink("/etc/passwd", wb_repo / "escape_passwd")
        os.symlink(str(self.root / "nonexistent_outside_dir"), wb_repo / "dangling_dir")

        with self.assertRaises(sandbox.SandboxPolicyError):
            sandbox.sandbox_read_file(str(wb_repo / "escape_read.txt"))
        with self.assertRaises(sandbox.SandboxPolicyError):
            sandbox.sandbox_read_file(str(wb_repo / "escape_passwd"))
        with self.assertRaises(sandbox.SandboxPolicyError):
            sandbox.sandbox_write_file(str(wb_repo / "escape_read.txt"), "pwned")
        with self.assertRaises(sandbox.SandboxPolicyError):
            sandbox.sandbox_write_file(str(wb_repo / "dangling_dir" / "pwn.txt"), "pwned")

        # Cannot write to host allowed dir, workbench root, .meta, or .git
        with self.assertRaises(sandbox.SandboxPolicyError):
            sandbox.sandbox_write_file(str(proj / "app.py"), "host mutation")
        with self.assertRaises(sandbox.SandboxPolicyError):
            sandbox.sandbox_write_file(str(self.workbench_dir / "top.txt"), "bad")
        with self.assertRaises(sandbox.SandboxPolicyError):
            sandbox.sandbox_write_file(str(self.workbench_dir / ".meta" / "demo.json"), "{}")
        with self.assertRaises(sandbox.SandboxPolicyError):
            sandbox.sandbox_write_file(str(wb_repo / ".git" / "hooks" / "pre-commit"), "#!/bin/sh\n")

        # Legitimate write inside workbench/<repo>/ succeeds
        wrote = sandbox.sandbox_write_file(str(wb_repo / "src" / "ok.py"), "x = 1\n")
        self.assertEqual(wrote["repo_name"], "demo")
        self.assertEqual((wb_repo / "src" / "ok.py").read_text(encoding="utf-8"), "x = 1\n")


class CommandFilterAndBwrapTests(SandboxTestBase):
    def test_command_filter_rejects_dangerous_and_allows_safe(self) -> None:
        wb_repo = self.workbench_dir / "myrepo"
        wb_repo.mkdir(parents=True)

        blocked_cmds = [
            "git push",
            "git push origin wmp/fix",
            "pytest && git push",
            "git -c color.ui=false push",
            'bash -c "git push"',
            "git rebase main",
            "git filter-branch --all",
            "git filter-repo --path foo",
            "git remote add evil https://example.com/a.git",
            "git remote set-url origin https://example.com/a.git",
            "git -C /outside/repo status",
            "git -C ../other status",
            "git --git-dir=/outside/.git log",
            "git --work-tree=/outside status",
            "rm -rf /",
            "rm -rf ~",
            "rm -rf ~/",
            "rm -rf /etc/passwd",
            "sudo ls",
            "chmod 777 /etc/passwd",
            "cp local.txt /outside/evil.txt",
            "git -C../other status",
            "git --git-dir /outside/.git log",
            "git --work-tree /outside status",
            "cp -t /outside local.txt",
            "cp --target-directory=/outside local.txt",
            "mv local.txt /outside/local.txt",
        ]
        for cmd in blocked_cmds:
            with self.assertRaises(sandbox.SandboxCommandError, msg=cmd):
                sandbox.shell_rules.validate_shell_command(cmd, workbench_repo_dir=wb_repo)

        allowed_cmds = [
            "pytest -q",
            "git status",
            "git -C . status",
            'git commit -m "feat: prevent git push and git rebase"',
            "git merge --no-edit origin/main",
            "rm -rf ./dist",
            "chmod +x ./run.sh",
            "cp /some/allowed/file.txt ./copied.txt",
            "git -Csrc status",
            "git --git-dir=.git log",
            "git --git-dir .git --work-tree . status",
            "cp -t ./sub local.txt",
            "CI=1 pytest -q && npm test",
        ]
        for cmd in allowed_cmds:
            sandbox.shell_rules.validate_shell_command(cmd, workbench_repo_dir=wb_repo)

    def test_bwrap_args_and_secret_overlays(self) -> None:
        allowed = self.root / "allowed_proj"
        allowed.mkdir(parents=True)
        (allowed / ".env").write_text("API_KEY=secret\n", encoding="utf-8")
        (allowed / "cert.pem").write_text("CERT", encoding="utf-8")
        (allowed / "api" / "conf").mkdir(parents=True)
        (allowed / "api" / "conf" / ".env").write_text("API_KEY=secret\n", encoding="utf-8")
        (allowed / ".ssh").mkdir()
        (allowed / ".ssh" / "id_rsa").write_text("KEY", encoding="utf-8")

        wb_repo = self.workbench_dir / "allowed_proj"
        wb_repo.mkdir(parents=True)
        script = self.workspace_dir / "test.py"
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
        script.write_text("print(1)\n", encoding="utf-8")

        with mock.patch("shutil.which", side_effect=lambda name: f"/usr/bin/{name}"):
            py_cmd = sandbox.runner.build_python_bwrap_cmd(script, workspace_dir=self.workspace_dir, timeout=30)
            self.assertIn("--unshare-all", py_cmd)
            self.assertNotIn("--share-net", py_cmd)
            self.assertIn("--clearenv", py_cmd)
            self.assertIn("--die-with-parent", py_cmd)
            self.assertIn("--new-session", py_cmd)
            self.assertIn(str(self.workspace_dir.resolve()), py_cmd)
            self.assertNotIn(str(allowed), py_cmd)

            sh_cmd = sandbox.runner.build_shell_bwrap_cmd(
                wb_repo, "pytest -q", timeout=60, allowed_dirs=[str(allowed)]
            )
            self.assertIn("--unshare-all", sh_cmd)
            self.assertNotIn("--share-net", sh_cmd)
            self.assertIn("--clearenv", sh_cmd)
            self.assertIn("--die-with-parent", sh_cmd)
            self.assertIn("--new-session", sh_cmd)

            joined = " ".join(sh_cmd)
            self.assertIn(f"--ro-bind {allowed} {allowed}", joined)
            self.assertIn(f"--ro-bind /dev/null {allowed / '.env'}", joined)
            self.assertIn(f"--ro-bind /dev/null {allowed / 'cert.pem'}", joined)
            self.assertIn(f"--ro-bind /dev/null {allowed / 'api' / 'conf' / '.env'}", joined)
            self.assertIn(f"--tmpfs {allowed / '.ssh'}", joined)
            self.assertIn(f"--bind {wb_repo} {wb_repo}", joined)

    def test_fail_closed_when_bwrap_missing(self) -> None:
        wb_repo = self.workbench_dir / "myrepo"
        wb_repo.mkdir(parents=True)

        with mock.patch("shutil.which", return_value=None):
            info = sandbox.detect_bwrap()
            self.assertFalse(info["available"])

            with self.assertRaises(sandbox.SandboxUnavailableError):
                asyncio.run(sandbox.run_python_sandboxed("print('should never run')", workspace_dir=self.workspace_dir))

            with self.assertRaises(sandbox.SandboxUnavailableError):
                asyncio.run(tools._tool_run_python("print('should never run')"))

            res_str = asyncio.run(tools.execute_tool("run_python", {"code": "print('should never run')"}))
            self.assertIn("Tool execution error (run_python)", res_str)
            self.assertIn("bwrap", res_str.lower())

            with self.assertRaises(sandbox.SandboxUnavailableError):
                asyncio.run(sandbox.sandbox_shell("myrepo", "echo hi"))

    def test_run_python_or_live_bwrap_isolation(self) -> None:
        if _can_run_live_bwrap():
            # Live kernel userns execution test
            with mock.patch.dict(os.environ, {"HF_TOKEN": "hf_super_secret_token_do_not_leak"}):
                out = asyncio.run(
                    sandbox.run_python_sandboxed(
                        "import os, socket\n"
                        "print('HF_TOKEN_IN_ENV:', 'HF_TOKEN' in os.environ)\n"
                        "try:\n"
                        "    socket.create_connection(('1.1.1.1', 80), timeout=1)\n"
                        "    print('NET:OPEN')\n"
                        "except OSError as e:\n"
                        "    print('NET:BLOCKED', type(e).__name__)\n",
                        workspace_dir=self.workspace_dir,
                    )
                )
            self.assertEqual(out["exit_code"], 0)
            self.assertIn("HF_TOKEN_IN_ENV: False", out["stdout"])
            self.assertIn("NET:BLOCKED", out["stdout"])

            # Live RO host dir enforcement inside sandbox_shell
            host_dir = self.root / "host_ro"
            host_dir.mkdir(parents=True)
            (host_dir / ".env").write_text("SECRET=xyz\n", encoding="utf-8")
            wb_repo = self.workbench_dir / "wb_live"
            wb_repo.mkdir(parents=True)
            sandbox.save_policy({"allowed_dirs": [str(host_dir)], "max_workbench_mb": 2048, "prune_days": 3})

            sh_out = asyncio.run(
                sandbox.sandbox_shell(
                    "wb_live",
                    f"(cat {host_dir / '.env'} 2>&1 || true) && (touch {host_dir / 'pwn'} 2>&1 || echo RO_BLOCKED) && echo ok > local.txt",
                )
            )
            self.assertEqual(sh_out["exit_code"], 0)
            self.assertNotIn("SECRET=xyz", sh_out["stdout"])
            self.assertIn("RO_BLOCKED", sh_out["stdout"])
            self.assertFalse((host_dir / "pwn").exists())
            self.assertEqual((wb_repo / "local.txt").read_text(encoding="utf-8").strip(), "ok")
        else:
            # Outer sandbox blocks nested user namespaces: verify real bwrap fails closed cleanly
            info = sandbox.detect_bwrap()
            self.assertFalse(info["available"])
            with self.assertRaises(sandbox.SandboxUnavailableError):
                asyncio.run(sandbox.run_python_sandboxed("print(1)", workspace_dir=self.workspace_dir))


class ProposalSandboxLifecycleTests(SandboxTestBase):
    def test_empty_detached_dirty_source_and_submodules(self) -> None:
        proj_root = self.root / "repos"
        empty_repo = _init_repo(proj_root / "empty_repo", branch="main", files=None)
        detached_repo = _init_repo(proj_root / "detached_repo", branch="main", files={"a.txt": "1\n"})
        _git(detached_repo, "checkout", "--detach", "HEAD")

        custom_repo = _init_repo(
            proj_root / "custom_repo",
            branch="develop",
            files={"app.py": "v = 1\n", ".gitmodules": '[submodule "sub"]\n'},
        )
        # Uncommitted change in source repo
        (custom_repo / "uncommitted.txt").write_text("draft\n", encoding="utf-8")

        sandbox.save_policy({"allowed_dirs": [str(proj_root)], "max_workbench_mb": 2048, "prune_days": 3})

        repos = sandbox.list_repos()
        by_name = {r["name"]: r for r in repos}
        self.assertFalse(by_name["empty_repo"]["has_commits"])
        self.assertEqual(by_name["detached_repo"]["branch"], "DETACHED")
        self.assertEqual(by_name["custom_repo"]["branch"], "develop")
        self.assertTrue(by_name["custom_repo"]["dirty"])

        self.assertEqual(sandbox.setup_workbench(str(empty_repo), "init")["status"], "empty_repo")
        self.assertEqual(sandbox.setup_workbench(str(detached_repo), "fix")["status"], "detached_head")

        res = sandbox.setup_workbench(str(custom_repo), "Add Feature!")
        self.assertEqual(res["status"], "ready")
        self.assertEqual(res["target_branch"], "develop")
        self.assertEqual(res["agent_branch"], "wmp/add-feature")
        self.assertTrue(res["source_dirty"])
        warnings_text = " ".join(res["warnings"]).lower()
        self.assertIn(".gitmodules", warnings_text)
        self.assertIn("uncommitted", warnings_text)

    def test_dirty_workbench_stale_merge_and_multi_repo_disambiguation(self) -> None:
        dir_a = self.root / "org_a" / "shared"
        dir_b = self.root / "org_b" / "shared"
        _init_repo(dir_a, branch="main", files={"file.txt": "line1\n"})
        _init_repo(dir_b, branch="trunk", files={"file.txt": "repo b\n"})

        sandbox.save_policy(
            {"allowed_dirs": [str(self.root / "org_a"), str(self.root / "org_b")], "max_workbench_mb": 2048, "prune_days": 3}
        )

        setup_a = sandbox.setup_workbench(str(dir_a), "task-a")
        setup_b = sandbox.setup_workbench(str(dir_b), "task-b")
        self.assertEqual(setup_a["repo_name"], "shared")
        self.assertEqual(setup_b["repo_name"], "org_b__shared")
        self.assertEqual(setup_b["target_branch"], "trunk")

        wb_a = Path(setup_a["workbench_path"])
        # Make an edit and commit in wb_a
        sandbox.sandbox_write_file(str(wb_a / "extra.txt"), "agent work\n")
        _git(wb_a, "add", "extra.txt")
        _git(wb_a, "commit", "-m", "feat: add extra")

        # Advance source repo dir_a on main (non-conflicting file)
        (dir_a / "upstream.txt").write_text("from upstream\n", encoding="utf-8")
        _git(dir_a, "add", "upstream.txt")
        _git(dir_a, "commit", "-m", "chore: upstream update")

        # Re-running setup on clean workbench syncs via git merge (not rebase)
        sync_res = sandbox.setup_workbench(str(dir_a), "task-a")
        self.assertEqual(sync_res["status"], "ready")
        self.assertTrue(sync_res["reused"])
        self.assertGreaterEqual(sync_res["synced_commits"], 1)
        self.assertTrue((wb_a / "upstream.txt").is_file())
        # Commit history preserves original agent commit + merge commit
        log_out = _git(wb_a, "log", "--oneline")
        self.assertIn("feat: add extra", log_out)

        # Dirty workbench protection: must NOT discard uncommitted files
        (wb_a / "wip.txt").write_text("keep me", encoding="utf-8")
        dirty_res = sandbox.setup_workbench(str(dir_a), "other-task")
        self.assertEqual(dirty_res["status"], "dirty_workbench")
        self.assertEqual((wb_a / "wip.txt").read_text(encoding="utf-8"), "keep me")

    def test_handoff_diff_human_merge_and_conflict_abort(self) -> None:
        # Include space in repo folder name to test shlex.quote escaping
        repo = _init_repo(self.root / "projects" / "my repo", branch="develop", files={"app.py": "val = 1\n"})
        sandbox.save_policy({"allowed_dirs": [str(self.root / "projects")], "max_workbench_mb": 2048, "prune_days": 3})

        setup_res = sandbox.setup_workbench(str(repo), "update-val")
        wb_name = setup_res["repo_name"]
        wb_path = Path(setup_res["workbench_path"])

        # 0 commits ahead -> handoff rejected
        with self.assertRaises(sandbox.SandboxError):
            sandbox.sandbox_handoff(wb_name, "nothing yet", False, "none")

        # Dirty workbench -> handoff rejected
        sandbox.sandbox_write_file(str(wb_path / "app.py"), "val = 2\n")
        with self.assertRaises(sandbox.SandboxError):
            sandbox.sandbox_handoff(wb_name, "uncommitted", False, "none")

        _git(wb_path, "add", "app.py")
        _git(wb_path, "commit", "-m", "feat: update val to 2")

        card = sandbox.sandbox_handoff(wb_name, "Updated val to 2", True, "pytest passed")
        self.assertTrue(card["handoff_card"])
        self.assertEqual(card["target_branch"], "develop")
        self.assertEqual(card["agent_branch"], "wmp/update-val")
        self.assertTrue(card["branch_matches"])
        self.assertEqual(len(card["commits"]), 1)
        self.assertIn(f"'{repo}'", card["commands"])
        self.assertNotIn("reset --hard", card["commands"])

        with mock.patch("app.main.ensure_api_key"), TestClient(app, base_url="http://127.0.0.1") as client:
            # GET /api/status summary + preset check
            st = client.get("/api/status")
            self.assertEqual(st.status_code, 200)
            st_json = st.json()
            self.assertIn("sandbox", st_json)
            self.assertEqual(st_json["sandbox"]["allowed_dir_count"], 1)
            self.assertEqual(st_json["sandbox"]["workbench_count"], 1)
            preset_ids = {p["id"]: p for p in st_json["presets"]}
            self.assertEqual(preset_ids["sandbox"]["max_tool_steps"], 25)
            group_ids = {g["id"] for g in st_json["tool_groups"]}
            self.assertIn("repo_sandbox", group_ids)

            # Read-only diff endpoint
            diff_resp = client.get(f"/api/sandbox/handoff/{wb_name}/diff")
            self.assertEqual(diff_resp.status_code, 200)
            self.assertIn("+val = 2", diff_resp.json()["diff"])

            # Merge requires confirm=True
            no_conf = client.post(f"/api/sandbox/handoff/{wb_name}/merge", json={"confirm": False})
            self.assertEqual(no_conf.status_code, 400)

            # Branch mismatch -> 409
            _git(repo, "checkout", "-b", "other_branch")
            br_mismatch = client.post(f"/api/sandbox/handoff/{wb_name}/merge", json={"confirm": True})
            self.assertEqual(br_mismatch.status_code, 409)
            self.assertTrue(br_mismatch.json()["branch_mismatch"])
            _git(repo, "checkout", "develop")

            # Dirty source repo -> 409 unless allow_dirty=True
            (repo / "untracked.txt").write_text("temp\n", encoding="utf-8")
            dirty_src = client.post(
                f"/api/sandbox/handoff/{wb_name}/merge",
                json={"confirm": True, "allow_dirty": False},
            )
            self.assertEqual(dirty_src.status_code, 409)
            self.assertTrue(dirty_src.json()["source_dirty"])
            (repo / "untracked.txt").unlink()

            # Successful human merge into non-main branch ('develop')
            ok_merge = client.post(f"/api/sandbox/handoff/{wb_name}/merge", json={"confirm": True})
            self.assertEqual(ok_merge.status_code, 200)
            self.assertTrue(ok_merge.json()["merged"])
            self.assertEqual(ok_merge.json()["target_branch"], "develop")
            self.assertEqual((repo / "app.py").read_text(encoding="utf-8"), "val = 2\n")

            # Now test merge conflict + clean abort
            (repo / "app.py").write_text("val = 999  # upstream change\n", encoding="utf-8")
            _git(repo, "add", "app.py")
            _git(repo, "commit", "-m", "chore: upstream conflicting edit")

            # Add conflicting commit in workbench without syncing
            sandbox.sandbox_write_file(str(wb_path / "app.py"), "val = 3  # agent conflicting edit\n")
            _git(wb_path, "add", "app.py")
            _git(wb_path, "commit", "-m", "feat: conflicting val 3")

            conflict_resp = client.post(f"/api/sandbox/handoff/{wb_name}/merge", json={"confirm": True})
            self.assertEqual(conflict_resp.status_code, 409)
            cdata = conflict_resp.json()
            self.assertFalse(cdata["merged"])
            self.assertTrue(cdata["conflict"])
            self.assertTrue(cdata["conflict_output"])
            # User source repo must remain completely clean & untouched!
            self.assertFalse((repo / ".git" / "MERGE_HEAD").exists())
            self.assertEqual(_git(repo, "status", "--porcelain"), "")
            self.assertEqual((repo / "app.py").read_text(encoding="utf-8"), "val = 999  # upstream change\n")

            # Stale clone sync conflict inside workbench is surfaced cleanly
            sync_conflict = sandbox.setup_workbench(str(repo), "update-val")
            self.assertEqual(sync_conflict["status"], "merge_conflict")
            self.assertIn("app.py", sync_conflict["conflicted_files"])
            _git(wb_path, "merge", "--abort")

            # Prune test (stale + single + all)
            meta_file = self.workbench_dir / ".meta" / f"{wb_name}.json"
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            meta["updated_at"] = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
            meta_file.write_text(json.dumps(meta), encoding="utf-8")

            prune_resp = client.post("/api/sandbox/workbench/prune", json={"all": False})
            self.assertEqual(prune_resp.status_code, 200)
            self.assertEqual(prune_resp.json()["removed"], [wb_name])
            self.assertFalse(wb_path.exists())

    def test_mocked_bwrap_exec_zero_env_and_execute_tool_dispatch(self) -> None:
        repo = _init_repo(self.root / "projects" / "tool_repo", branch="main", files={"mod.py": "x = 1\n"})
        sandbox.save_policy({"allowed_dirs": [str(self.root / "projects")], "max_workbench_mb": 2048, "prune_days": 3})

        repos_json = json.loads(asyncio.run(tools.execute_tool("sandbox_list_repos", {})))
        self.assertEqual(len(repos_json), 1)
        self.assertEqual(repos_json[0]["name"], "tool_repo")

        setup_json = json.loads(
            asyncio.run(tools.execute_tool("sandbox_setup", {"repo_path": str(repo), "task_slug": "check"}))
        )
        self.assertEqual(setup_json["status"], "ready")
        wb_path = Path(setup_json["workbench_path"])

        write_json = json.loads(
            asyncio.run(tools.execute_tool("sandbox_write_file", {"path": f"{wb_path}/mod.py", "content": "x = 42\n"}))
        )
        self.assertEqual(write_json["repo_name"], "tool_repo")

        read_json = json.loads(
            asyncio.run(tools.execute_tool("sandbox_read_file", {"path": f"{wb_path}/mod.py"}))
        )
        self.assertIn("x = 42", read_json["content"])

        # Verify run_python passes empty host env={} and uses bwrap binary
        fake_proc = mock.AsyncMock()
        fake_proc.returncode = 0
        fake_proc.stdout.read.side_effect = [b"ok\n", b""]
        fake_proc.stderr.read.side_effect = [b""]

        with (
            mock.patch("shutil.which", side_effect=lambda n: f"/usr/bin/{n}"),
            mock.patch.dict(os.environ, {"HF_TOKEN": "hf_do_not_pass"}),
            mock.patch("asyncio.create_subprocess_exec", return_value=fake_proc) as exec_mock,
        ):
            res_str = asyncio.run(tools.execute_tool("run_python", {"code": "print('ok')"}))
            parsed = json.loads(res_str)
            self.assertEqual(parsed["exit_code"], 0)
            self.assertEqual(parsed["stdout"].strip(), "ok")
            call_args, call_kwargs = exec_mock.call_args
            self.assertEqual(call_args[0], "/usr/bin/bwrap")
            self.assertEqual(call_kwargs["env"], {})

            fake_proc.stdout.read.side_effect = [b""]
            fake_proc.stderr.read.side_effect = [b""]
            sh_str = asyncio.run(
                tools.execute_tool("sandbox_shell", {"repo_name": "tool_repo", "command": "pytest -q"})
            )
            self.assertEqual(json.loads(sh_str)["exit_code"], 0)


if __name__ == "__main__":
    unittest.main()
