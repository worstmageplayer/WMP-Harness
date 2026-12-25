import json
from pathlib import Path
from typing import Any

from ..atomic_files import write_json
from .common import meta_dir, now_iso


def meta_path(wb_name: str) -> Path:
    return meta_dir() / f"{wb_name}.json"


def load_meta(wb_name: str) -> dict[str, Any] | None:
    try:
        data = json.loads(meta_path(wb_name).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def load_all_meta() -> dict[str, dict[str, Any]]:
    loaded = {path.stem: load_meta(path.stem) for path in sorted(meta_dir().glob("*.json"))}
    return {name: meta for name, meta in loaded.items() if meta is not None}


def save_meta(
    wb_name: str,
    source_repo: str,
    target_branch: str,
    agent_branch: str,
    own_files: bool = False,
) -> None:
    existing = load_meta(wb_name) or {}
    now = now_iso()
    meta = {
        "name": wb_name,
        "source_repo": source_repo,
        "target_branch": target_branch,
        "agent_branch": agent_branch,
        "created_at": existing.get("created_at") or now,
        "updated_at": now,
        "own_files": own_files or bool(existing.get("own_files")),
    }
    write_json(meta_path(wb_name), meta)


def touch_meta(wb_name: str) -> None:
    meta = load_meta(wb_name)
    if meta:
        meta["updated_at"] = now_iso()
        write_json(meta_path(wb_name), meta)
