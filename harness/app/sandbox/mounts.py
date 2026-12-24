import os
from pathlib import Path

from .. import config
from .common import is_within, resolved
from .policy import hard_blocked_dirs
from .secret_files import SENSITIVE_CHILD_NAMES, git_config_has_credentials, has_secret_word, is_secret_path

SCAN_DEPTH = 4
MAX_SECRET_FILES = 500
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


def _hidden_dirs(current: Path, names: list[str], blocked: set[Path]) -> list[Path]:
    hidden = []
    for name in names:
        real = resolved(current / name)
        if name in SENSITIVE_CHILD_NAMES or has_secret_word(name) or any(is_within(real, path) for path in blocked):
            hidden.append(current / name)
    return hidden


def _is_visible_secret(path: Path, root: Path) -> bool:
    if path.is_symlink() and not (path.exists() and is_within(resolved(path), root)):
        return False
    return path.is_file() and is_secret_path(path, root=root)


def find_secrets(root: Path) -> tuple[list[Path], list[Path]]:
    files: list[Path] = []
    dirs: list[Path] = []
    blocked = {path for path, _ in hard_blocked_dirs() if path != Path("/")}
    for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        current = Path(dirpath)
        hidden = _hidden_dirs(current, dirnames, blocked)
        dirs.extend(hidden)
        git_config = current / ".git" / "config"
        if (
            ".git" in dirnames
            and current / ".git" not in hidden
            and not git_config.is_symlink()
            and git_config_has_credentials(git_config)
        ):
            files.append(git_config)
        too_deep = len(current.parts) - len(root.parts) >= SCAN_DEPTH
        dirnames[:] = [
            name for name in dirnames if not too_deep and name not in SKIP_WALK_DIRS and current / name not in hidden
        ]
        for name in filenames:
            if _is_visible_secret(current / name, root):
                files.append(current / name)
                if len(files) >= MAX_SECRET_FILES:
                    return files, dirs
    return files, dirs


def _harness_secrets(root: Path) -> tuple[list[Path], list[Path]]:
    project = resolved(config.PROJECT_ROOT)
    if not is_within(project, root):
        return [], []
    env_file = project / ".env"
    dirs = (project / ".git", resolved(config.DATA_DIR))
    return [env_file] if env_file.is_file() else [], [path for path in dirs if path.is_dir()]


def readonly_mount_args(dirs: list[Path]) -> list[str]:
    roots = sorted({resolved(d) for d in dirs if d.expanduser().is_dir()}, key=lambda p: len(p.parts))
    args: list[str] = []
    masked: set[Path] = set()

    def mask(files: list[Path], folders: list[Path]) -> None:
        for path in folders:
            if path not in masked:
                args.extend(["--tmpfs", str(path)])
        for path in files:
            if path not in masked:
                args.extend(["--ro-bind", "/dev/null", str(path)])
        masked.update(files, folders)

    for root in roots:
        args.extend(["--ro-bind", str(root), str(root)])
        mask(*find_secrets(root))
        mask(*_harness_secrets(root))
    return args
