from datetime import datetime, timezone
from pathlib import Path

from .. import config


class SandboxError(Exception):
    pass


class GitError(SandboxError):
    pass


class SandboxUnavailableError(RuntimeError):
    pass


class SandboxCommandError(PermissionError):
    pass


class SandboxPolicyError(PermissionError):
    pass


def workbench_dir() -> Path:
    return Path(config.WORKBENCH_DIR)


def workbench_root() -> Path:
    return resolved(workbench_dir())


def meta_dir() -> Path:
    return workbench_dir() / ".meta"


def resolved(path: str | Path) -> Path:
    return Path(path).expanduser().resolve(strict=False)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def is_within(path: Path, root: Path) -> bool:
    return path == root or root in path.parents
