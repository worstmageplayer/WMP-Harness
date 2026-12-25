import os
import time
from pathlib import Path
from typing import Iterable

from .. import config
from .common import SandboxUnavailableError, is_within, resolved
from .policy import hard_blocked_dirs
from .secret_files import (
    GIT_CONFIG_NAMES,
    SENSITIVE_CHILD_NAMES,
    git_config_has_credentials,
    has_known_secret_name,
    has_secret_name,
    has_secret_word,
)

MAX_SECRETS = 3000
SCAN_SECONDS = 20.0
SKIP_WALK_DIRS = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "target",
        "__pycache__",
        ".worktrees",
        ".meta",
        "dist",
        "build",
    }
)


DEPENDENCY_DIRS = frozenset({"node_modules", ".venv", "venv", "__pycache__"})
CODE_SUFFIXES = frozenset(
    {".c", ".cjs", ".css", ".h", ".html", ".js", ".jsx", ".map", ".md", ".mjs", ".mts", ".py", ".pyc", ".pyi", ".rst", ".so", ".ts", ".tsx"}
)
GIT_DATA_DIRS = frozenset({"objects", "refs", "logs", "hooks", "info", "lfs"})


def _real_paths(paths: Iterable[Path], root: Path) -> list[Path]:
    real = (resolved(path) if path.is_symlink() else path for path in paths)
    return [path for path in real if is_within(path, root) and path != root]


def _is_secret_folder(name: str, is_dependency: bool) -> bool:
    return name in SENSITIVE_CHILD_NAMES or name.lower() == ".env" or (has_secret_word(name) and not is_dependency)


def _is_secret_file(path: Path, is_dependency: bool) -> bool:
    if path.name in GIT_CONFIG_NAMES:
        return git_config_has_credentials(path)
    if is_dependency and path.suffix.lower() in CODE_SUFFIXES:
        return has_known_secret_name(path.name)
    return has_secret_name(path.name)


def find_secrets(root: Path) -> tuple[list[Path], list[Path]]:
    files: list[Path] = []
    dirs: list[Path] = []
    blocked = {path for path, _ in hard_blocked_dirs() if path != Path("/")}
    deadline = time.monotonic() + SCAN_SECONDS
    for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        current = Path(dirpath)
        inside = current.relative_to(root).parts
        if ".git" in inside:
            dirnames[:] = [name for name in dirnames if name not in GIT_DATA_DIRS]
            files.extend(_real_paths(filter(git_config_has_credentials, (current / name for name in GIT_CONFIG_NAMES)), root))
        else:
            is_dependency = not DEPENDENCY_DIRS.isdisjoint(inside)
            hidden = [name for name in dirnames if _is_secret_folder(name, is_dependency) or current / name in blocked]
            dirs.extend(path for path in _real_paths((current / name for name in hidden), root) if path.is_dir())
            dirnames[:] = [name for name in dirnames if name not in hidden]
            secret = [path for path in (current / name for name in filenames) if _is_secret_file(path, is_dependency)]
            files.extend(path for path in _real_paths(secret, root) if path.is_file())
        if len(files) + len(dirs) > MAX_SECRETS or time.monotonic() > deadline:
            raise SandboxUnavailableError(
                f"'{root}' is too large to check for secret files, so the command was not run. "
                "Ask the user to replace it with a smaller folder in the Sandbox tab."
            )
    return files, dirs


def _harness_secrets(root: Path) -> tuple[list[Path], list[Path]]:
    project = resolved(config.PROJECT_ROOT)
    if not is_within(project, root):
        return [], []
    env_file = project / ".env"
    dirs = (project / ".git", resolved(config.DATA_DIR))
    return [env_file] if env_file.is_file() else [], [path for path in dirs if path.is_dir()]


def _mask_args(files: list[Path], folders: list[Path]) -> list[str]:
    args: list[str] = []
    for path in dict.fromkeys(folders):
        args.extend(["--tmpfs", str(path)])
    for path in dict.fromkeys(files):
        args.extend(["--ro-bind", "/dev/null", str(path)])
    return args


def readonly_mount_args(dirs: list[Path]) -> list[str]:
    roots = sorted({resolved(d) for d in dirs if d.expanduser().is_dir()}, key=lambda p: len(p.parts))
    args: list[str] = []
    for root in roots:
        files, folders = find_secrets(root)
        harness_files, harness_folders = _harness_secrets(root)
        args.extend(["--ro-bind", str(root), str(root)])
        args.extend(_mask_args([*files, *harness_files], [*folders, *harness_folders]))
    return args
