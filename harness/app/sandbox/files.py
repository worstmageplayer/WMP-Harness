import os
from pathlib import Path
from typing import Any, Iterator

from ..safe_files import read_bytes, write_bytes
from ..text_edit import replace_in_file
from .common import is_within, resolved, workbench_root
from .meta import touch_meta
from .mounts import SKIP_WALK_DIRS
from .paths import validate_read_path, validate_write_path
from .policy import allowed_roots, blocked_reasons_for
from .secret_files import is_secret_path

MAX_ENTRIES = 500
MAX_READ_LINES = 500
MAX_READ_CHARS = 24000
MAX_READ_BYTES = 20_000_000


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _visible_entries(target: Path, max_depth: int) -> Iterator[dict[str, Any]]:
    workbench, allowed = workbench_root(), allowed_roots()
    secret_root = next((root for root in [workbench, *allowed] if is_within(target, root)), target)

    def visible(path: Path, own_root: Path) -> bool:
        real = resolved(path)
        if blocked_reasons_for(real) or is_secret_path(real, root=secret_root):
            return False
        return any(is_within(real, root) for root in [own_root, *allowed])

    for dirpath, dirnames, filenames in os.walk(target, topdown=True, followlinks=False):
        current = Path(dirpath)
        folders = [d for d in sorted(dirnames) if d not in SKIP_WALK_DIRS and visible(current / d, target)]
        for name in folders:
            yield {"path": str((current / name).relative_to(target)), "type": "dir"}
        dirnames[:] = folders if len(current.parts) - len(target.parts) + 1 < max_depth else []
        for name in sorted(filenames):
            path = current / name
            if not is_secret_path(path, root=secret_root) and visible(path, workbench):
                yield {"path": str(path.relative_to(target)), "type": "file", "size": _size(path)}


def sandbox_list_files(path: str, max_depth: int = 2) -> dict[str, Any]:
    target = validate_read_path(path)
    if not target.exists():
        raise FileNotFoundError(f"Path does not exist: {path}")
    if target.is_file():
        entries = [{"path": target.name, "type": "file", "size": target.stat().st_size}]
        return {"root": str(target), "entries": entries, "truncated": False}
    found = _visible_entries(target, max(1, min(int(max_depth or 2), 5)))
    entries = [entry for entry, _ in zip(found, range(MAX_ENTRIES))]
    return {"root": str(target), "entries": entries, "truncated": len(entries) >= MAX_ENTRIES}


def sandbox_read_file(path: str, start_line: int = 1, end_line: int = 300) -> dict[str, Any]:
    target = validate_read_path(path)
    if not target.is_file():
        raise FileNotFoundError(f"File does not exist: {path}")

    first = max(1, int(start_line or 1))
    last = max(first, min(int(end_line or first + 299), first + MAX_READ_LINES - 1))
    root = next(root for root in [workbench_root(), *allowed_roots()] if is_within(target, root))
    data, size = read_bytes(root, target, MAX_READ_BYTES)
    lines = data.decode("utf-8", errors="replace").splitlines()
    content = "\n".join(lines[first - 1 : last])
    if len(content) > MAX_READ_CHARS:
        content = content[:MAX_READ_CHARS] + (
            f"\n[...only the first {MAX_READ_CHARS:,} characters of these lines are shown. "
            "The file on disk is complete; read a smaller line range to see the rest...]"
        )
    if size > len(data):
        content += f"\n[...this file is very large, so only the lines in its first {MAX_READ_BYTES // 1_000_000} MB can be read...]"
    return {
        "path": str(target),
        "start_line": first,
        "end_line": min(last, len(lines)) if lines else first,
        "total_lines": len(lines),
        "content": content,
    }


def _touch_repo_of(target: Path) -> str:
    repo_name = target.relative_to(workbench_root()).parts[0]
    touch_meta(repo_name)
    return repo_name


def sandbox_write_file(path: str, content: str) -> dict[str, Any]:
    target = validate_write_path(path)
    data = content.encode("utf-8")
    write_bytes(workbench_root(), target, data)
    return {
        "path": str(target),
        "repo_name": _touch_repo_of(target),
        "bytes": len(data),
        "lines": len(content.splitlines()),
    }


def sandbox_edit_file(path: str, old_text: str, new_text: str, replace_all: bool = False) -> dict[str, Any]:
    target = validate_write_path(path)
    if not target.is_file():
        raise FileNotFoundError(f"File does not exist: {path}")
    replaced = replace_in_file(target, old_text, new_text, replace_all, root=workbench_root())
    return {"path": str(target), "repo_name": _touch_repo_of(target), "replaced": replaced}
