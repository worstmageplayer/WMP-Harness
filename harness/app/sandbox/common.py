import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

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


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
