import hashlib
import os
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .common import (
    GitError,
    SandboxPolicyError,
    SandboxUnavailableError,
    is_within,
    meta_dir,
    resolved,
    workbench_dir,
    workbench_root,
)
from .git import git_branch, git_dirty, git_run
from .meta import load_all_meta, meta_path
from .paths import validate_repo_name
from .policy import allowed_roots, blocked_reasons_for, load_policy


def workbench_folders() -> list[Path]:
    root = workbench_dir()
    if not root.is_dir():
        return []
    return [child for child in sorted(root.iterdir()) if child.name != ".meta" and child.is_dir()]


def _size_mb(root: Path) -> float:
    total = 0
    for dirpath, _, filenames in os.walk(root, followlinks=False):
        for name in filenames:
            path = Path(dirpath) / name
            try:
                if not path.is_symlink():
                    total += path.stat().st_size
            except OSError:
                pass
    return round(total / (1024 * 1024), 2)


def total_size_mb() -> float:
    return _size_mb(workbench_dir())


def _safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip(".-") or "repo"


def workbench_name_for(source_repo: Path) -> str:
    source = str(source_repo)
    all_meta = load_all_meta()
    for name, meta in all_meta.items():
        if meta.get("source_repo") == source:
            return name

    base = _safe_name(source_repo.name)
    with_parent = f"{_safe_name(source_repo.parent.name or 'parent')}__{base}"
    for name in (base, with_parent):
        if name not in all_meta and not (workbench_dir() / name).exists():
            return name
    digest = hashlib.sha1(source.encode("utf-8")).hexdigest()[:6]
    return f"{with_parent}__{digest}"


def allowed_source_repo(repo_path: Path) -> Path:
    folder = resolved(repo_path)
    if blocked_reasons_for(folder):
        raise SandboxPolicyError(f"Access denied: '{repo_path}' is inside a hard-blocked path.")
    roots = allowed_roots()
    if not any(is_within(folder, root) for root in roots):
        raise SandboxPolicyError(f"Access denied: '{repo_path}' is not inside any whitelisted directory.")
    if not folder.is_dir():
        raise FileNotFoundError(f"Repository directory does not exist: {folder}")
    res = git_run(folder, "rev-parse", "--show-toplevel")
    if res.returncode != 0:
        raise ValueError(f"Directory is not a git repository: {folder}")
    top = resolved(res.stdout.strip())
    if not any(is_within(top, root) for root in roots):
        raise SandboxPolicyError(f"Git repository root '{top}' is outside whitelisted directories.")
    return top


def _is_merged(item: dict[str, Any], folder: Path) -> bool:
    tip = git_run(folder, "rev-parse", "--verify", f"refs/heads/{item['agent_branch']}")
    source = Path(item["source_repo"])
    if tip.returncode != 0 or not source.is_dir():
        return False
    target = f"refs/heads/{item['target_branch']}"
    return git_run(source, "merge-base", "--is-ancestor", tip.stdout.strip(), target).returncode == 0


def _add_git_state(item: dict[str, Any], folder: Path) -> None:
    if not (folder / ".git").exists():
        return
    try:
        item["dirty"] = git_dirty(folder)
        item["agent_branch"] = item["agent_branch"] or git_branch(folder, "")
        if item["target_branch"] and item["agent_branch"]:
            commits = f"origin/{item['target_branch']}..{item['agent_branch']}"
            res = git_run(folder, "rev-list", "--count", commits)
            if res.returncode == 0:
                item["commits_ahead"] = int(res.stdout.strip())
                item["unmerged"] = item["commits_ahead"] > 0 and not _is_merged(item, folder)
    except GitError as exc:
        item["problem"] = str(exc)
    except (SandboxUnavailableError, ValueError):
        pass


def _is_before(moment: str, cutoff: datetime) -> bool:
    try:
        when = datetime.fromisoformat(moment)
    except ValueError:
        return False
    return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)) < cutoff


def _describe(folder: Path, meta: dict[str, Any], cutoff: datetime) -> dict[str, Any]:
    changed = datetime.fromtimestamp(folder.stat().st_mtime, tz=timezone.utc).isoformat()
    updated_at = meta.get("updated_at") or changed
    item = {
        "name": folder.name,
        "workbench_path": str(folder),
        "source_repo": meta.get("source_repo", ""),
        "target_branch": str(meta.get("target_branch") or ""),
        "agent_branch": str(meta.get("agent_branch") or ""),
        "commits_ahead": 0,
        "unmerged": False,
        "dirty": False,
        "problem": "",
        "size_mb": _size_mb(folder),
        "created_at": meta.get("created_at") or updated_at,
        "updated_at": updated_at,
        "stale": _is_before(updated_at, cutoff),
    }
    _add_git_state(item, folder)
    return item


def list_workbenches() -> list[dict[str, Any]]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=load_policy()["prune_days"])
    all_meta = load_all_meta()
    return [_describe(folder, all_meta.get(folder.name) or {}, cutoff) for folder in workbench_folders()]


def _remove(name: str) -> None:
    folder = workbench_root() / name
    if folder.exists():
        shutil.rmtree(folder)
    meta_path(name).unlink(missing_ok=True)
    (meta_dir() / f"{name}.bundle").unlink(missing_ok=True)


def prune_workbenches(all_clones: bool = False, repo_name: str | None = None) -> list[str]:
    if not workbench_dir().is_dir():
        return []
    if repo_name:
        names = [validate_repo_name(repo_name).name]
        if not (workbench_root() / names[0]).exists() and not meta_path(names[0]).exists():
            raise FileNotFoundError(f"Workbench '{repo_name}' not found.")
    elif all_clones:
        names = [folder.name for folder in workbench_folders()]
    else:
        names = [workbench["name"] for workbench in list_workbenches() if workbench["stale"]]
    for name in names:
        _remove(name)
    if all_clones and not repo_name:
        for pattern in ("*.json", "*.bundle"):
            for path in meta_dir().glob(pattern):
                path.unlink(missing_ok=True)
    return names
