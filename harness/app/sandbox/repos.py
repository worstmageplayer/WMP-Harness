import os
from pathlib import Path
from typing import Any, Iterator

from .common import SandboxError, SandboxUnavailableError, resolved, workbench_dir
from .git import git_branch, git_dirty, git_run
from .meta import load_all_meta
from .mounts import SKIP_WALK_DIRS
from .policy import allowed_roots, blocked_reasons_for
from .secret_files import has_known_secret_name, is_secret_path

SEARCH_DEPTH = 3


def committed_secrets(repo: Path) -> list[str]:
    res = git_run(repo, "ls-files", "-z")
    names = res.stdout.split("\x00") if res.returncode == 0 else []
    return [name for name in names if has_known_secret_name(name.rsplit("/", 1)[-1])]


def _git_info(repo: Path) -> dict[str, Any]:
    try:
        dirty = git_dirty(repo)
        has_commits = git_run(repo, "rev-parse", "--verify", "HEAD").returncode == 0
        head = git_run(repo, "rev-parse", "--short", "HEAD") if has_commits else None
        return {
            "branch": git_branch(repo, "DETACHED") if has_commits else "UNBORN",
            "head_sha": head.stdout.strip() if head and head.returncode == 0 else None,
            "dirty": dirty,
            "has_commits": has_commits,
            "committed_secrets": committed_secrets(repo),
            "problem": "",
        }
    except (SandboxError, SandboxUnavailableError) as exc:
        return {
            "branch": "",
            "head_sha": None,
            "dirty": False,
            "has_commits": True,
            "committed_secrets": [],
            "problem": str(exc),
        }


def _find_repos(root: Path) -> Iterator[Path]:
    for dirpath, dirnames, _ in os.walk(root, topdown=True, followlinks=False):
        current = Path(dirpath)
        subdirs = [d for d in sorted(dirnames) if d not in SKIP_WALK_DIRS and not d.startswith(".")]
        dirnames.clear()
        if blocked_reasons_for(resolved(current)) or (current != root and is_secret_path(current, root=root)):
            continue
        if (current / ".git").exists():
            yield resolved(current)
        elif len(current.parts) - len(root.parts) < SEARCH_DEPTH:
            dirnames.extend(subdirs)


def _workbenches_by_source() -> dict[str, list[str]]:
    by_source: dict[str, list[str]] = {}
    for name, meta in load_all_meta().items():
        if (workbench_dir() / name).is_dir():
            by_source.setdefault(str(meta.get("source_repo", "")), []).append(name)
    return by_source


def list_repos() -> list[dict[str, Any]]:
    workbenches = _workbenches_by_source()
    found = dict.fromkeys(repo for root in allowed_roots() for repo in _find_repos(root))
    repos = [
        {"name": repo.name, "path": str(repo), **_git_info(repo), "active_workbenches": workbenches.get(str(repo), [])}
        for repo in found
    ]
    return sorted(repos, key=lambda r: (r["name"].lower(), r["path"]))
