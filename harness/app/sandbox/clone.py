import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .bwrap import require_bwrap
from .common import meta_dir, workbench_root
from .git import git_branch, git_clone, git_dirty, git_run
from .meta import save_meta
from .policy import load_policy
from .repos import committed_secrets
from .workbenches import allowed_source_repo, total_size_mb, workbench_name_for


class SetupStopped(Exception):
    def __init__(self, status: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.answer = {"status": status, **details, "message": message}


@dataclass
class Clone:
    name: str
    path: Path
    source_repo: Path
    target_branch: str
    agent_branch: str
    source_dirty: bool = False
    warnings: list[str] = field(default_factory=list)

    @property
    def upstream(self) -> str:
        return f"origin/{self.target_branch}"

    def describe(self) -> dict[str, Any]:
        return {
            "repo_name": self.name,
            "workbench_path": str(self.path),
            "source_repo": str(self.source_repo),
            "target_branch": self.target_branch,
            "agent_branch": self.agent_branch,
            "warnings": self.warnings,
        }

    def save(self, own_files: bool = False) -> None:
        save_meta(self.name, str(self.source_repo), self.target_branch, self.agent_branch, own_files)


def _slugify(task_slug: str) -> str:
    slug = re.sub(r"^(wmp|qwen|agent)/", "", str(task_slug or "").strip().lower())
    slug = re.sub(r"[^a-z0-9]+", "-", slug).strip("-")
    return slug[:48].strip("-") or "task"


def _target_branch(source: Path) -> str:
    if git_run(source, "rev-parse", "--verify", "HEAD").returncode != 0:
        raise SetupStopped(
            "empty_repo",
            "Source repository has no commits yet (HEAD does not exist). Create an initial commit first.",
            source_repo=str(source),
        )
    branch = git_run(source, "symbolic-ref", "--short", "HEAD")
    if branch.returncode != 0:
        sha = git_run(source, "rev-parse", "--short", "HEAD").stdout.strip()
        raise SetupStopped(
            "detached_head",
            f"Source repository is in detached HEAD state at {sha}. Ask the user which branch to target.",
            source_repo=str(source),
            head_sha=sha,
        )
    return branch.stdout.strip()


def _plan(source: Path, task_slug: str) -> Clone:
    target = _target_branch(source)
    name = workbench_name_for(source)
    clone = Clone(
        name=name,
        path=workbench_root() / name,
        source_repo=source,
        target_branch=target,
        agent_branch=f"wmp/{_slugify(task_slug)}",
        source_dirty=git_dirty(source),
    )
    if (source / ".gitmodules").exists():
        clone.warnings.append(
            "Repository contains .gitmodules; submodules are not initialized inside the air-gapped workbench."
        )
    if clone.source_dirty:
        clone.warnings.append(
            f"Source repository has uncommitted changes; the workbench reflects only the last committed state on '{target}'."
        )
    secret = committed_secrets(source)
    if secret:
        clone.warnings.append(
            f"The repository has files committed that look like secrets ({', '.join(secret[:5])}), "
            "so the workbench has a readable copy. Tell the user, and don't open them."
        )
    return clone


def _stop_if_dirty(clone: Clone) -> None:
    status = git_run(clone.path, "status", "--porcelain")
    if status.returncode != 0:
        raise SetupStopped("error", f"Couldn't check '{clone.name}' for changes: {status.stderr.strip()}", repo_name=clone.name)
    changes = status.stdout.strip()
    if not changes:
        return
    git_run(clone.path, "fetch", "origin", clone.target_branch, source_repo=clone.source_repo)
    clone.agent_branch = git_branch(clone.path, "DETACHED")
    clone.save()
    raise SetupStopped(
        "dirty_workbench",
        f"Workbench '{clone.name}' has uncommitted changes. "
        "Do NOT discard them automatically — ask the user whether to commit, keep, or discard them.",
        **clone.describe(),
        source_dirty=clone.source_dirty,
        dirty_files=[line for line in changes.splitlines() if line.strip()],
    )


def _switch_to_agent_branch(clone: Clone) -> None:
    branch = clone.agent_branch
    if git_branch(clone.path, "") == branch:
        return
    exists = git_run(clone.path, "rev-parse", "--verify", f"refs/heads/{branch}").returncode == 0
    res = git_run(clone.path, "checkout", *([branch] if exists else ["-b", branch, clone.upstream]))
    if res.returncode != 0:
        raise SetupStopped("error", f"Failed to checkout '{branch}': {res.stderr.strip()}", repo_name=clone.name)


def _merge_upstream(clone: Clone) -> int:
    count = git_run(clone.path, "rev-list", "--count", f"HEAD..{clone.upstream}")
    behind = int(count.stdout.strip() or "0") if count.returncode == 0 else 0
    if not behind:
        return 0
    merge = git_run(clone.path, "merge", "--no-edit", clone.upstream)
    if merge.returncode != 0:
        unmerged = git_run(clone.path, "diff", "--name-only", "--diff-filter=U").stdout.splitlines()
        clone.save()
        raise SetupStopped(
            "merge_conflict",
            f"Merging updates from '{clone.upstream}' into '{clone.agent_branch}' produced conflicts inside the workbench. "
            "Resolve the conflict markers inside the workbench, run tests, and commit the merge.",
            **clone.describe(),
            conflicted_files=[name for name in unmerged if name.strip()],
            conflict_output=(merge.stdout + "\n" + merge.stderr).strip(),
        )
    return behind


def _update(clone: Clone) -> int:
    if not (clone.path / ".git").exists():
        raise SetupStopped(
            "error", f"Workbench path '{clone.path}' exists but is not a valid git clone.", repo_name=clone.name
        )
    git_run(clone.path, "remote", "set-url", "origin", str(clone.source_repo))
    _stop_if_dirty(clone)
    fetch = git_run(clone.path, "fetch", "origin", source_repo=clone.source_repo)
    if fetch.returncode != 0:
        raise SetupStopped(
            "error", f"Failed to fetch from source repository: {fetch.stderr.strip()}", repo_name=clone.name
        )
    _switch_to_agent_branch(clone)
    synced = _merge_upstream(clone)
    clone.save()
    return synced


def _create(clone: Clone) -> None:
    used, limit = total_size_mb(), float(load_policy()["max_workbench_mb"])
    if used >= limit:
        raise SetupStopped(
            "error",
            f"Workbench storage limit reached ({used} MB / {limit} MB). "
            "Prune stale workbenches in the Sandbox tab before creating a new clone.",
        )

    meta_dir().mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="clone-", dir=meta_dir()) as staging_dir:
        staged = Path(staging_dir) / clone.name
        cloned = git_clone(clone.source_repo, staged)
        if cloned.returncode != 0:
            raise SetupStopped("error", f"git clone failed: {cloned.stderr.strip()}")
        git_run(staged, "config", "user.name", "WMP Harness Sandbox")
        git_run(staged, "config", "user.email", "sandbox@local")
        git_run(staged, "config", "commit.gpgsign", "false")
        checkout = git_run(staged, "checkout", "-f", "-b", clone.agent_branch, clone.upstream, timeout=300.0)
        if checkout.returncode != 0:
            raise SetupStopped(
                "error", f"Failed to create branch '{clone.agent_branch}': {checkout.stderr.strip()}"
            )
        staged.rename(clone.path)
    clone.save(own_files=True)


def setup_workbench(repo_path: str, task_slug: str) -> dict[str, Any]:
    require_bwrap()
    source = allowed_source_repo(Path(repo_path))
    try:
        clone = _plan(source, task_slug)
        reused = clone.path.exists()
        synced = 0
        if reused:
            synced = _update(clone)
        else:
            _create(clone)
    except SetupStopped as stopped:
        return stopped.answer
    return {
        "status": "ready",
        "reused": reused,
        "synced_commits": synced,
        **clone.describe(),
        "source_dirty": clone.source_dirty,
    }
