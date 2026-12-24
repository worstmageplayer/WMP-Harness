import os
import subprocess
import threading
from pathlib import Path
from typing import Any

from .bwrap import bwrap_command, refuse_if_not_started
from .common import SandboxUnavailableError, is_within, meta_dir, resolved, workbench_root, write_json
from .meta import load_meta, meta_path
from .mounts import readonly_mount_args
from .secret_files import git_config_has_credentials

SAFE_GIT_FLAGS = (
    "-c",
    "core.fsmonitor=false",
    "-c",
    f"core.hooksPath={os.devnull}",
    "-c",
    "safe.bareRepository=explicit",
)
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
        "GIT_TERMINAL_PROMPT": "0",
    }


def _source_mount_args(source_repo: Path) -> list[str]:
    mounts = readonly_mount_args([source_repo])
    res = git_run(source_repo, "rev-parse", "--git-common-dir")
    if res.returncode != 0:
        return mounts
    common = resolved(source_repo / res.stdout.strip())
    if not is_within(common, resolved(source_repo)):
        mounts.extend(["--ro-bind", str(common), str(common)])
    cfg = common / "config"
    if git_config_has_credentials(cfg):
        blank = meta_dir() / "blank"
        blank.parent.mkdir(parents=True, exist_ok=True)
        blank.touch()
        mounts.extend(["--ro-bind", str(blank), str(cfg)])
    alternates = common / "objects" / "info" / "alternates"
    if alternates.is_file():
        for line in alternates.read_text(encoding="utf-8", errors="replace").splitlines():
            objects = resolved(common / "objects" / line)
            if line and not line.startswith("#") and objects.is_dir():
                mounts.extend(["--ro-bind", str(objects), str(objects)])
    return mounts


def run_in_workbench(
    repo_dir: Path,
    argv: list[str],
    source_repo: Path | None = None,
    timeout: float = 30.0,
    stdout: Any = subprocess.PIPE,
) -> subprocess.CompletedProcess[str]:
    source_mounts = _source_mount_args(source_repo) if source_repo else []
    res = subprocess.run(
        bwrap_command(
            argv,
            mounts=[*source_mounts, "--bind", str(repo_dir), str(repo_dir)],
            env={**_git_env(), "PATH": "/usr/bin:/bin"},
            cwd=repo_dir,
        ),
        stdin=subprocess.DEVNULL,
        stdout=stdout,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        timeout=timeout,
        env={},
        check=False,
    )
    refuse_if_not_started(res.returncode, res.stderr)
    return res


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
) -> subprocess.CompletedProcess[str]:
    repo = resolved(repo_dir)
    if is_within(repo, workbench_root()):
        if repo.parent == workbench_root():
            ensure_own_files(repo)
        return run_in_workbench(
            repo,
            ["git", *SAFE_GIT_FLAGS, *args],
            source_repo=source_repo,
            timeout=timeout,
            stdout=stdout,
        )
    return subprocess.run(
        ["git", *SAFE_GIT_FLAGS, "-C", str(repo_dir), *args],
        stdout=stdout,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
        env=_git_env(),
        check=False,
    )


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
    return bool(git_run(repo_dir, "status", "--porcelain").stdout.strip())


def git_clone(source_repo: Path, dest_dir: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *SAFE_GIT_FLAGS, "clone", "--no-hardlinks", "--no-checkout", str(source_repo), str(dest_dir)],
        capture_output=True,
        text=True,
        timeout=300.0,
        env=_git_env(),
        check=False,
    )
