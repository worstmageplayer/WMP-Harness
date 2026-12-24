import re
import tempfile
from pathlib import Path
from typing import Any

from .common import meta_dir
from .git import git_branch, git_dirty, git_run, identity_args
from .handoff import fetch_target, open_handoff

COMMIT_ID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


class MergeRefused(Exception):
    def __init__(self, message: str, **details: Any) -> None:
        super().__init__(message)
        self.answer = {"status_code": 409, "merged": False, "conflict": False, **details, "message": message}


def _import_branch(workbench: Path, source_repo: Path, target_branch: str, agent_branch: str) -> str:
    def refuse(reason: str) -> MergeRefused:
        return MergeRefused(f"Failed to fetch '{agent_branch}' from workbench: {reason}")

    ref = f"refs/heads/{agent_branch}"
    tip = git_run(workbench, "rev-parse", "--verify", f"{ref}^{{commit}}")
    commit_id = tip.stdout.strip()
    if tip.returncode != 0 or not COMMIT_ID.fullmatch(commit_id):
        raise refuse(tip.stderr.strip() or "the branch does not exist.")
    if git_run(source_repo, "cat-file", "-e", f"{commit_id}^{{commit}}").returncode == 0:
        return commit_id

    fetch_target(workbench, source_repo, target_branch)
    with tempfile.TemporaryDirectory(prefix="merge-", dir=meta_dir()) as tmp_dir:
        bundle = Path(tmp_dir) / "branch.bundle"
        revisions = (ref, f"^refs/remotes/origin/{target_branch}")
        with bundle.open("wb") as fh:
            created = git_run(workbench, "bundle", "create", "-", *revisions, timeout=300.0, stdout=fh)
        if created.returncode != 0:
            raise refuse(created.stderr.strip() or "git bundle failed.")
        fetched = git_run(source_repo, "fetch", "--no-tags", str(bundle), ref, timeout=300.0)
        if fetched.returncode != 0:
            raise refuse(fetched.stderr.strip() or "git fetch failed.")
    return commit_id


def _refuse_unless_ready(workbench: Path, source_repo: Path, target_branch: str, allow_dirty: bool) -> None:
    if git_dirty(workbench):
        raise MergeRefused(
            "Workbench has uncommitted changes; commit or clean them inside the workbench before merging."
        )
    current = git_branch(source_repo, "DETACHED")
    if current != target_branch:
        raise MergeRefused(
            f"Source repository is on '{current}', expected '{target_branch}'. "
            f"Switch back to '{target_branch}' before merging.",
            branch_mismatch=True,
            current_source_branch=current,
            target_branch=target_branch,
        )
    if git_dirty(source_repo) and not allow_dirty:
        raise MergeRefused(
            "Source repository has uncommitted changes. Commit/stash them first, or confirm allow_dirty=true.",
            source_dirty=True,
        )


def _merge(source_repo: Path, commit_id: str, message: str) -> None:
    res = git_run(source_repo, *identity_args(source_repo), "merge", "--no-edit", "-m", message, commit_id)
    if res.returncode == 0:
        return
    output = "\n".join(part for part in (res.stdout.strip(), res.stderr.strip()) if part)
    conflicted = bool(git_run(source_repo, "ls-files", "--unmerged").stdout.strip())
    git_run(source_repo, "merge", "--abort")
    if conflicted:
        raise MergeRefused(
            "Merge conflicted and was safely aborted — your source repository is untouched.",
            conflict=True,
            conflict_output=output,
        )
    raise MergeRefused("Git couldn't merge the changes. Your repo is unchanged.", output=output)


def merge_handoff(repo_name: str, confirm: bool = False, allow_dirty: bool = False) -> dict[str, Any]:
    if not confirm:
        return {
            "status_code": 400,
            "merged": False,
            "message": "Human confirmation (confirm=true) is required before merging.",
        }
    workbench, source_repo, meta = open_handoff(repo_name)
    target_branch = str(meta["target_branch"])
    agent_branch = str(meta.get("agent_branch") or "") or git_branch(workbench, "")
    try:
        _refuse_unless_ready(workbench, source_repo, target_branch, allow_dirty)
        commit_id = _import_branch(workbench, source_repo, target_branch, agent_branch)
        _merge(source_repo, commit_id, f"Merge branch '{agent_branch}' of {workbench}")
    except MergeRefused as refused:
        return refused.answer

    head = git_run(source_repo, "rev-parse", "--short", "HEAD")
    commit = head.stdout.strip() if head.returncode == 0 else ""
    return {
        "status_code": 200,
        "merged": True,
        "commit": commit,
        "target_branch": target_branch,
        "agent_branch": agent_branch,
        "message": f"Merged '{agent_branch}' into '{target_branch}' ({commit}).",
    }
