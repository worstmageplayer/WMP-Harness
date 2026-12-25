import os
import subprocess
import threading
from pathlib import Path
from typing import Any

from ..atomic_files import write_json
from ..capped import TooMuchOutput, run_capped
from .bwrap import bwrap_command, refuse_if_not_started, with_limits
from .common import GitError, SandboxError, SandboxUnavailableError, is_within, meta_dir, resolved, workbench_root
from .meta import load_meta, meta_path
from .mounts import readonly_mount_args
from .secret_files import git_config_has_credentials

MAX_OUTPUT_BYTES = 64_000_000
SAFE_GIT_FLAGS = (
    "-c",
    "core.fsmonitor=false",
    "-c",
    f"core.hooksPath={os.devnull}",
    "-c",
    "safe.bareRepository=explicit",
)
GIT_TIMED_OUT = 124
OWN_FILES_SCRIPT = (
    "find . -type f -links +1 -exec sh -c "
    "'for f; do cp -p \"$f\" \"$f.wmp-own\" && mv -f \"$f.wmp-own\" \"$f\" || exit 1; done' sh {} +"
)
_own_files_lock = threading.Lock()


def _git_env() -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": "/nonexistent",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_TERMINAL_PROMPT": "0",
    }


def common_git_dir(repo: Path) -> Path | None:
    git_dir = repo / ".git"
    try:
        if git_dir.is_file():
            pointer = git_dir.read_text(encoding="utf-8", errors="replace").strip()
            git_dir = repo / pointer.removeprefix("gitdir:").strip()
        git_dir = resolved(git_dir)
        shared = git_dir / "commondir"
        common = resolved(git_dir / shared.read_text(encoding="utf-8").strip()) if shared.is_file() else git_dir
    except OSError:
        return None
    return common if (common / "objects").is_dir() and (common / "HEAD").is_file() else None


def _borrowed_objects(objects: Path, seen: set[Path]) -> set[Path]:
    alternates = objects / "info" / "alternates"
    if not alternates.is_file():
        return seen
    for line in alternates.read_text(encoding="utf-8", errors="replace").splitlines():
        borrowed = resolved(objects / line)
        if line and not line.startswith("#") and borrowed.is_dir() and borrowed.name == "objects" and borrowed not in seen:
            seen.add(borrowed)
            _borrowed_objects(borrowed, seen)
    return seen


def _borrowed_mount_args(common: Path) -> list[str]:
    borrowed = sorted(_borrowed_objects(common / "objects", set()))
    return [part for objects in borrowed for part in ("--ro-bind", str(objects), str(objects))]


def _source_mount_args(source_repo: Path) -> list[str]:
    mounts = readonly_mount_args([source_repo])
    common = common_git_dir(source_repo)
    if common is None:
        return mounts
    if not is_within(common, resolved(source_repo)):
        mounts.extend(["--ro-bind", str(common), str(common)])
    cfg = common / "config"
    if git_config_has_credentials(cfg):
        blank = meta_dir() / "blank"
        blank.parent.mkdir(parents=True, exist_ok=True)
        blank.touch()
        mounts.extend(["--ro-bind", str(blank), str(cfg)])
    return [*mounts, *_borrowed_mount_args(common)]


def _own_mount_args(repo: Path, writable: bool) -> list[str]:
    top = next((folder for folder in (repo, *repo.parents) if (folder / ".git").exists()), repo)
    bind = "--bind" if writable else "--ro-bind"
    common = common_git_dir(top)
    folders = [top] if common is None or is_within(common, top) else [top, common]
    mounts = [part for folder in folders for part in (bind, str(folder), str(folder))]
    return [*mounts, *(_borrowed_mount_args(common) if common else [])]


def _run_in_sandbox(
    folder: Path,
    argv: list[str],
    mounts: list[str],
    timeout: float,
    stdout: Any = subprocess.PIPE,
    clip: int | None = None,
) -> subprocess.CompletedProcess[str]:
    try:
        res = run_capped(
            bwrap_command(with_limits(argv), mounts=mounts, env={**_git_env(), "PATH": "/usr/bin:/bin"}, cwd=folder),
            limit=clip or MAX_OUTPUT_BYTES,
            timeout=timeout,
            clip=clip is not None,
            stdout=stdout,
            env={},
        )
    except TooMuchOutput as exc:
        raise SandboxError(f"git was stopped: {exc}") from exc
    out, err = (part.decode("utf-8", errors="replace") for part in (res.stdout, res.stderr))
    refuse_if_not_started(res.returncode, err)
    return subprocess.CompletedProcess(argv, res.returncode, out, err)


def run_in_workbench(
    repo_dir: Path,
    argv: list[str],
    source_repo: Path | None = None,
    timeout: float = 30.0,
    stdout: Any = subprocess.PIPE,
    clip: int | None = None,
) -> subprocess.CompletedProcess[str]:
    source_mounts = _source_mount_args(source_repo) if source_repo else []
    return _run_in_sandbox(repo_dir, argv, [*source_mounts, "--bind", str(repo_dir), str(repo_dir)], timeout, stdout, clip)


def ensure_own_files(wb_repo: Path) -> None:
    with _own_files_lock:
        meta = load_meta(wb_repo.name)
        if meta and meta.get("own_files"):
            return
        res = run_in_workbench(wb_repo, ["/bin/sh", "-c", OWN_FILES_SCRIPT], timeout=600.0)
        if res.returncode != 0:
            raise SandboxUnavailableError(
                f"Workbench '{wb_repo.name}' still shares files with the source repository and could not be separated. "
                "Delete it in the Sandbox tab and set it up again."
            )
        if meta:
            meta["own_files"] = True
            write_json(meta_path(wb_repo.name), meta)


def git_run(
    repo_dir: Path,
    *args: str,
    timeout: float = 30.0,
    source_repo: Path | None = None,
    stdout: Any = subprocess.PIPE,
    writable: bool = False,
    readable: Path | None = None,
    clip: int | None = None,
) -> subprocess.CompletedProcess[str]:
    repo = resolved(repo_dir)
    try:
        if is_within(repo, workbench_root()):
            if repo.parent == workbench_root():
                ensure_own_files(repo)
            return run_in_workbench(
                repo,
                ["git", *SAFE_GIT_FLAGS, *args],
                source_repo=source_repo,
                timeout=timeout,
                stdout=stdout,
                clip=clip,
            )
        mounts = _own_mount_args(repo, writable)
        if readable:
            mounts.extend(["--ro-bind", str(readable), str(readable)])
        return _run_in_sandbox(repo, ["git", *SAFE_GIT_FLAGS, *args], mounts, timeout, stdout, clip)
    except subprocess.TimeoutExpired as exc:
        return subprocess.CompletedProcess(exc.cmd, GIT_TIMED_OUT, "", f"git took longer than {timeout:.0f} seconds")


def identity_args(repo_dir: Path) -> list[str]:
    args: list[str] = []
    for key in ("user.name", "user.email"):
        if git_run(repo_dir, "config", "--get", key).returncode == 0:
            continue
        res = subprocess.run(
            ["git", "config", "--global", "--includes", "--get", key],
            capture_output=True,
            text=True,
            timeout=30.0,
            cwd="/",
            check=False,
        )
        value = res.stdout.strip()
        if res.returncode == 0 and value:
            args.extend(["-c", f"{key}={value}"])
    return args


def git_branch(repo_dir: Path, default: str) -> str:
    res = git_run(repo_dir, "symbolic-ref", "--short", "HEAD")
    return res.stdout.strip() if res.returncode == 0 else default


def git_dirty(repo_dir: Path) -> bool:
    res = git_run(repo_dir, "status", "--porcelain")
    if res.returncode != 0:
        reason = res.stderr.strip() or f"git status ended with code {res.returncode}"
        raise GitError(f"Couldn't check '{repo_dir.name}' for changes: {reason}")
    return bool(res.stdout.strip())


def git_clone(source_repo: Path, dest_dir: Path) -> subprocess.CompletedProcess[str]:
    parent = resolved(dest_dir.parent)
    return run_in_workbench(
        parent,
        ["git", *SAFE_GIT_FLAGS, "clone", "--no-hardlinks", "--no-checkout", str(source_repo), str(parent / dest_dir.name)],
        source_repo=source_repo,
        timeout=300.0,
    )
