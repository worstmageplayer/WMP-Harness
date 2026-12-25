import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))

from live_harness import LiveHarness

FILES = {"app.py": "def add(a, b):\n    return a - b\n", "README.md": "# Demo\n", "docs/guide.md": "one\ntwo\nthree\n", ".env": "KEY=1\n"}


class LiveSandboxCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.h = LiveHarness()
        cls.addClassCleanup(cls.h.close)
        if not cls.h.call("GET", "/api/sandbox/status")["bwrap"]["available"]:
            raise unittest.SkipTest("bubblewrap is not available")
        cls.conv_id = cls.h.new_chat()

    def tool(self, name: str, **args: Any) -> Any:
        text = self.h.run_tool(self.conv_id, "repo_sandbox", f"sandbox_{name}", args)
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text

    def allow(self, path: Path) -> dict[str, Any]:
        return self.h.call("POST", "/api/sandbox/whitelist", {"path": str(path)})

    def workbench(self, name: str, task: str = "Fix add") -> tuple[Path, dict[str, Any]]:
        repo = self.h.make_repo(name, FILES)
        self.allow(repo)
        return repo, self.tool("setup", repo_path=str(repo), task_slug=task)

    def shell(self, repo_name: str, command: str, **args: Any) -> dict[str, Any]:
        return self.tool("shell", repo_name=repo_name, command=command, **args)

    def commit(self, repo_name: str, file: str, text: str, message: str) -> None:
        self.tool("write_file", path=f"{repo_name}/{file}", content=text)
        done = self.shell(repo_name, f'git add -A && git commit -m "{message}"')
        self.assertEqual(done["exit_code"], 0, done)

    def status_of(self, name: str) -> dict[str, Any]:
        return next(w for w in self.h.call("GET", "/api/sandbox/status")["workbenches"] if w["name"] == name)


class FolderTests(LiveSandboxCase):
    def test_folders_and_repositories(self) -> None:
        repo = self.h.make_repo("listed", FILES)
        nested = self.h.make_repo("group/inner", FILES)
        self.assertEqual(self.h.call("POST", "/api/sandbox/whitelist/check", {"path": str(repo)})["path"], str(repo))
        status = self.allow(repo.parent)
        self.assertEqual([d["path"] if isinstance(d, dict) else d for d in status["allowed_dirs"]], [str(repo.parent)])
        found = {r["name"]: r for r in self.tool("list_repos")}
        self.assertEqual((found["listed"]["path"], found["listed"]["branch"], found["listed"]["dirty"]), (str(repo), "main", False))
        self.assertEqual(found["inner"]["path"], str(nested))
        self.assertEqual(found["listed"]["head_sha"], self.h.git(repo, "rev-parse", "HEAD")[: len(found["listed"]["head_sha"])])
        (repo / "new.txt").write_text("x")
        self.assertTrue(next(r for r in self.tool("list_repos") if r["name"] == "listed")["dirty"])
        self.h.call("DELETE", f"/api/sandbox/whitelist?path={quote(str(repo.parent))}")
        self.assertEqual(self.tool("list_repos"), [])
        self.assertIn("not inside any whitelisted", self.tool("setup", repo_path=str(repo), task_slug="x"))
        self.assertEqual(self.h.request("POST", "/api/sandbox/whitelist/check", {"path": ""}).status, 400)

    def test_reading_files(self) -> None:
        repo = self.h.make_repo("readable", {**FILES, "node_modules/x.js": "1", "a/b/c/d.txt": "deep"})
        self.allow(repo)
        listed = {e["path"]: e["type"] for e in self.tool("list_files", path=str(repo))["entries"]}
        self.assertEqual(
            listed, {"README.md": "file", "a": "dir", "a/b": "dir", "app.py": "file", "docs": "dir", "docs/guide.md": "file"}
        )
        deep = [e["path"] for e in self.tool("list_files", path=str(repo), max_depth=5)["entries"]]
        self.assertIn("a/b/c/d.txt", deep)
        part = self.tool("read_file", path=str(repo / "docs/guide.md"), start_line=2, end_line=3)
        self.assertEqual((part["content"], part["start_line"], part["end_line"], part["total_lines"]), ("two\nthree", 2, 3, 3))
        self.assertIn("does not exist", self.tool("read_file", path=str(repo / "none.md")))
        self.assertIn("does not exist", self.tool("list_files", path=str(repo / "none")))


    def test_a_broken_repository_only_marks_itself(self) -> None:
        good, bad = self.h.make_repo("mixed/good", FILES), self.h.make_repo("mixed/bad", FILES)
        self.allow(good.parent)
        (bad / ".git" / "index").write_bytes(b"garbage")
        found = {r["name"]: r for r in self.h.call("GET", "/api/sandbox/status")["repos"]}
        self.assertEqual((found["good"]["problem"], found["good"]["branch"]), ("", "main"))
        self.assertIn("Couldn't check 'bad' for changes", found["bad"]["problem"])
        self.h.call("DELETE", f"/api/sandbox/whitelist?path={quote(str(good.parent))}")


class WorkbenchTests(LiveSandboxCase):
    def test_from_setup_to_merge(self) -> None:
        repo, made = self.workbench("journey")
        self.assertEqual((made["status"], made["reused"], made["target_branch"], made["agent_branch"]), ("ready", False, "main", "wmp/fix-add"))
        name = made["repo_name"]
        self.assertEqual(self.tool("read_file", path=f"{name}/app.py")["total_lines"], 2)
        self.assertEqual(self.tool("edit_file", path=f"{name}/app.py", old_text="a - b", new_text="a + b")["replaced"], 1)
        self.assertIn("Tool execution error", self.tool("edit_file", path=f"{name}/app.py", old_text="zzz", new_text=""))
        self.assertTrue(self.status_of(name)["dirty"])
        self.assertIn("uncommitted changes", self.tool("handoff", repo_name=name, summary="s", tests_ran=True, test_notes="n"))
        tested = self.shell(name, 'python3 -B -c "import app; print(app.add(2, 3))"')
        self.assertEqual((tested["exit_code"], tested["stdout"].strip()), (0, "5"), tested)
        self.assertEqual(self.shell(name, 'git commit -am "Fix add"')["exit_code"], 0)

        card = self.tool("handoff", repo_name=name, summary="Fixed add", tests_ran=True, test_notes="ran it")
        self.assertEqual((card["repo_name"], card["source_repo"], card["summary"]), (name, str(repo), "Fixed add"))
        self.assertEqual([c["subject"] for c in card["commits"]], ["Fix add"])
        self.assertIn("app.py", card["diff_stat"])
        row = self.status_of(name)
        self.assertEqual((row["commits_ahead"], row["dirty"], row["stale"]), (1, False, False))

        diff = self.h.call("GET", f"/api/sandbox/handoff/{name}/diff")
        self.assertIn("+    return a + b", diff["diff"])
        self.assertTrue(diff["branch_matches"])
        self.assertIn("a - b", (repo / "app.py").read_text())

        url = f"/api/sandbox/handoff/{name}/merge"
        self.assertNotEqual(self.h.request("POST", url, {"confirm": False}).status, 200)
        self.assertIn("a - b", (repo / "app.py").read_text())
        merged = self.h.call("POST", url, {"confirm": True})
        self.assertTrue(merged["merged"])
        self.assertIn("a + b", (repo / "app.py").read_text())
        self.assertEqual(self.h.git(repo, "status", "--porcelain"), "")
        self.assertIn("Fix add", self.h.git(repo, "log", "--format=%s"))

    def test_shell_output_and_limits(self) -> None:
        _, made = self.workbench("shelly")
        name = made["repo_name"]
        self.assertEqual(self.shell(name, "ls").get("stdout", "").split(), ["README.md", "app.py", "docs"])
        failed = self.shell(name, "ls nothing-here")
        self.assertNotEqual(failed["exit_code"], 0)
        self.assertIn("nothing-here", failed["stderr"])
        flood = self.shell(name, "python3 -c \"print('z' * 200000)\"")
        self.assertLess(len(flood["stdout"]), 60000)
        slow = self.shell(name, "sleep 30", timeout=1)
        self.assertIn("timed out", json.dumps(slow).lower())
        self.assertIn("Tool execution error", self.shell("no-such-workbench", "ls"))

    def test_setup_again_brings_in_new_commits(self) -> None:
        repo, made = self.workbench("syncing")
        name = made["repo_name"]
        self.commit(name, "mine.txt", "mine\n", "Mine")
        (repo / "theirs.txt").write_text("theirs\n")
        self.h.git(repo, "add", "-A")
        self.h.git(repo, "commit", "-qm", "Theirs")
        again = self.tool("setup", repo_path=str(repo), task_slug="Fix add")
        self.assertEqual((again["status"], again["reused"], again["synced_commits"], again["repo_name"]), ("ready", True, 1, name))
        self.assertEqual(sorted(p.name for p in Path(again["workbench_path"]).glob("*.txt")), ["mine.txt", "theirs.txt"])

        other = self.tool("setup", repo_path=str(repo), task_slug="Another job")
        self.assertEqual((other["repo_name"], other["agent_branch"]), (name, "wmp/another-job"))
        self.assertFalse((Path(other["workbench_path"]) / "mine.txt").exists())

        self.tool("write_file", path=f"{name}/half.txt", content="half")
        dirty = self.tool("setup", repo_path=str(repo), task_slug="Fix add")
        self.assertEqual((dirty["status"], dirty["dirty_files"]), ("dirty_workbench", ["?? half.txt"]))

    def test_conflicts_leave_the_repository_alone(self) -> None:
        repo, made = self.workbench("clash")
        name = made["repo_name"]
        self.commit(name, "README.md", "# Mine\n", "Mine")
        (repo / "README.md").write_text("# Theirs\n")
        self.h.git(repo, "commit", "-qam", "Theirs")
        before = self.h.git(repo, "rev-parse", "HEAD")
        res = self.h.request("POST", f"/api/sandbox/handoff/{name}/merge", {"confirm": True})
        self.assertEqual((res.status, res.json()["conflict"]), (409, True))
        self.assertIn("README.md", res.json()["conflict_output"])
        self.assertEqual((self.h.git(repo, "rev-parse", "HEAD"), self.h.git(repo, "status", "--porcelain")), (before, ""))

        synced = self.tool("setup", repo_path=str(repo), task_slug="Fix add")
        self.assertEqual((synced["status"], synced["conflicted_files"]), ("merge_conflict", ["README.md"]))
        self.assertIn("unresolved merge", self.tool("handoff", repo_name=name, summary="s", tests_ran=False, test_notes=""))
        self.commit(name, "README.md", "# Both\n", "Both")
        self.assertTrue(self.h.call("POST", f"/api/sandbox/handoff/{name}/merge", {"confirm": True})["merged"])
        self.assertEqual((repo / "README.md").read_text(), "# Both\n")

    def test_merge_waits_for_a_clean_repo_on_the_right_branch(self) -> None:
        repo, made = self.workbench("careful")
        name = made["repo_name"]
        self.commit(name, "mine.txt", "mine\n", "Mine")
        url = f"/api/sandbox/handoff/{name}"
        self.h.git(repo, "checkout", "-qb", "side")
        self.assertFalse(self.h.call("GET", f"{url}/diff")["branch_matches"])
        self.assertNotEqual(self.h.request("POST", f"{url}/merge", {"confirm": True}).status, 200)
        self.h.git(repo, "checkout", "-q", "main")
        (repo / "README.md").write_text("# Editing\n")
        self.assertTrue(self.h.call("GET", f"{url}/diff")["source_dirty"])
        self.assertNotEqual(self.h.request("POST", f"{url}/merge", {"confirm": True}).status, 200)
        self.assertFalse((repo / "mine.txt").exists())
        self.assertTrue(self.h.call("POST", f"{url}/merge", {"confirm": True, "allow_dirty": True})["merged"])
        self.assertEqual(((repo / "mine.txt").read_text(), (repo / "README.md").read_text()), ("mine\n", "# Editing\n"))

    def test_repositories_that_cannot_be_used_yet(self) -> None:
        empty = self.h.home / "projects" / "empty"
        empty.mkdir(parents=True)
        self.h.git(empty, "init", "-q", "-b", "main")
        self.allow(empty)
        self.assertEqual(self.tool("setup", repo_path=str(empty), task_slug="x")["status"], "empty_repo")
        loose = self.h.make_repo("loose", FILES)
        self.allow(loose)
        self.h.git(loose, "checkout", "-q", "--detach")
        self.assertEqual(self.tool("setup", repo_path=str(loose), task_slug="x")["status"], "detached_head")

    def test_same_name_twice_and_removing_workbenches(self) -> None:
        _, first = self.workbench("twins/one/demo")
        _, second = self.workbench("twins/two/demo")
        self.assertEqual(first["repo_name"], "demo")
        self.assertNotEqual(first["repo_name"], second["repo_name"])
        _, old = self.workbench("oldest")
        meta_file = self.h.data / "workbench/.meta" / f"{old['repo_name']}.json"
        meta = json.loads(meta_file.read_text())
        meta["updated_at"] = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        meta_file.write_text(json.dumps(meta))
        self.assertTrue(self.status_of(old["repo_name"])["stale"])
        self.assertEqual(self.h.call("POST", "/api/sandbox/workbench/prune", {})["removed"], [old["repo_name"]])
        self.assertEqual(self.h.call("POST", "/api/sandbox/workbench/prune", {"repo_name": "demo"})["removed"], ["demo"])
        self.assertEqual(self.h.request("POST", "/api/sandbox/workbench/prune", {"repo_name": "demo"}).status, 404)
        rest = self.h.call("POST", "/api/sandbox/workbench/prune", {"all": True})
        self.assertIn(second["repo_name"], rest["removed"])
        self.assertEqual(rest["status"]["workbenches"], [])


if __name__ == "__main__":
    unittest.main()
