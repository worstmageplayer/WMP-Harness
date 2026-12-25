from pathlib import Path
from typing import Any

from .git import GIT_TIMED_OUT, git_branch, git_dirty, git_run, identity_args
from .handoff import open_handoff
from .review import ImportFailed, branch_bundle, branch_commit, fetch_target, has_commit


class MergeRefused(Exception):
    def __init__(self, message: str, **details: Any) -> None:
        super().__init__(message)
        self.answer = {"status_code": 409, "merged": False, "conflict": False, **details, "message": message}


def _import_commit(workbench: Path, source_repo: Path, target_branch: str, agent_branch: str, reviewed: str) -> str:
    try:
        commit = branch_commit(workbench, agent_branch)
        if reviewed and commit != reviewed:
            raise MergeRefused("The model changed the branch after you opened this. Refresh to see the changes.", changed=True)
        if has_commit(source_repo, commit):
            return commit
        fetch_target(workbench, source_repo, target_branch)
        with branch_bundle(workbench, agent_branch, target_branch) as bundle:
            ref = f"refs/heads/{agent_branch}"
            fetched = git_run(
                source_repo, "fetch", "--no-tags", str(bundle), ref, timeout=300.0, writable=True, readable=bundle
            )
        if fetched.returncode != 0:
            raise ImportFailed(fetched.stderr.strip() or "git fetch failed.")
        if not has_commit(source_repo, commit):
            raise ImportFailed("the branch changed while it was being read.")
    except ImportFailed as exc:
        raise MergeRefused(f"Failed to fetch '{agent_branch}' from workbench: {exc}") from exc
    return commit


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
    res = git_run(source_repo, *identity_args(source_repo), "merge", "--no-edit", "-m", message, commit_id, timeout=300.0, writable=True)
    if res.returncode == 0:
        return
    output = "\n".join(part for part in (res.stdout.strip(), res.stderr.strip()) if part)
    conflicted = bool(git_run(source_repo, "ls-files", "--unmerged").stdout.strip())
    git_run(source_repo, "merge", "--abort", timeout=300.0, writable=True)
    if conflicted:
        raise MergeRefused(
            "Merge conflicted and was safely aborted — your source repository is untouched.",
            conflict=True,
            conflict_output=output,
        )
    if res.returncode == GIT_TIMED_OUT:
        raise MergeRefused("Git took too long and was stopped. Check your repo with git status.", output=output)
    raise MergeRefused("Git couldn't merge the changes. Your repo is unchanged.", output=output)


def merge_handoff(
    repo_name: str, confirm: bool = False, allow_dirty: bool = False, commit: str | None = None
) -> dict[str, Any]:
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
        commit_id = _import_commit(workbench, source_repo, target_branch, agent_branch, commit or "")
        _merge(source_repo, commit_id, f"Merge branch '{agent_branch}' of {workbench}")
    except MergeRefused as refused:
        return refused.answer

    head = git_run(source_repo, "rev-parse", "--short", "HEAD")
    merged = head.stdout.strip() if head.returncode == 0 else ""
    return {
        "status_code": 200,
        "merged": True,
        "commit": merged,
        "target_branch": target_branch,
        "agent_branch": agent_branch,
        "message": f"Merged '{agent_branch}' into '{target_branch}' ({merged}).",
    }
