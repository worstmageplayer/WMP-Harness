import asyncio
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Collection

import httpx

from . import docker_control as dc
from . import huggingface
from .config import get_runtime_config
from .speed import SpeedMeter

_FILES_TTL_S = 600.0
_FAILED_TTL_S = 60.0
_STALLED_S = 60.0
_PART_SUFFIXES = (".downloadInProgress", ".incomplete")

_files_cache: dict[str, tuple[float, list[dict[str, Any]] | None]] = {}
_meters: dict[tuple[str, str], SpeedMeter] = {}


@dataclass
class _Amount:
    downloaded: int = 0
    total: int = 0
    estimated: bool = False
    current_file: str | None = None
    shards_completed: int = 0
    shards_total: int = 0


def format_size(num_bytes: int) -> str:
    if num_bytes <= 0:
        return "0.0 GB"
    gb = num_bytes / 1024**3
    return f"{gb:.1f} GB" if gb >= 1.0 else f"{num_bytes / 1024**2:.0f} MB"


def _format_speed(bps: float) -> str:
    mbps = bps / 1024**2
    return f"{mbps:.1f} MB/s" if mbps >= 1.0 else f"{bps / 1024:.0f} KB/s"


def _format_eta(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds}s"
    mins, rem_s = divmod(seconds, 60)
    if mins < 60:
        return f"{mins}m {rem_s:02d}s"
    hours, rem_m = divmod(mins, 60)
    return f"{hours}h {rem_m:02d}m"


async def _repo_files(repo: str) -> list[dict[str, Any]] | None:
    if "/" not in repo:
        return None
    now = time.monotonic()
    if repo in _files_cache:
        since, files = _files_cache[repo]
        if now - since < (_FAILED_TTL_S if files is None else _FILES_TTL_S):
            return files
    try:
        async with httpx.AsyncClient(timeout=5.0, follow_redirects=True) as client:
            files = await huggingface.gguf_files(client, repo, "main")
    except huggingface.HubError:
        files = None
    _files_cache[repo] = (now, files)
    return files


def _active_parts(blobs_dir: Path, skip_oids: Collection[str]) -> list[tuple[str, int]]:
    try:
        entries = list(blobs_dir.iterdir())
    except OSError:
        return []
    found: list[tuple[float, str, int]] = []
    for entry in entries:
        suffix = next((s for s in _PART_SUFFIXES if entry.name.endswith(s)), None)
        oid = entry.name.removesuffix(suffix) if suffix else ""
        if not oid or oid in skip_oids:
            continue
        try:
            st = entry.stat()
        except OSError:
            continue
        if time.time() - st.st_mtime <= _STALLED_S:
            found.append((st.st_mtime, oid, st.st_size))
    found.sort(key=lambda part: part[0], reverse=True)
    return [(oid, size) for _, oid, size in found]


def _blob_size(blob: Path) -> int | None:
    try:
        return blob.stat().st_size
    except OSError:
        return None


def _measure(files: list[dict[str, Any]], repo: str, quant: str, parts: list[tuple[str, int]], blobs_dir: Path) -> _Amount:
    by_quant: dict[str, list[dict[str, Any]]] = {}
    current = None
    current_quant = ""
    for file in files:
        if dc._is_mmproj_filename(file["path"].rsplit("/", 1)[-1]):
            continue
        file_quant = dc._tree_entry_quant_id(file["path"], repo).lower()
        by_quant.setdefault(file_quant, []).append(file)
        if file["oid"] == parts[0][0]:
            current, current_quant = file, file_quant

    wanted = by_quant.get(quant.lower(), [])
    if current and current not in wanted:
        wanted = by_quant[current_quant] if current_quant else [current]

    amount = _Amount(current_file=current["path"].rsplit("/", 1)[-1] if current else None, shards_total=len(wanted))
    part_sizes = dict(parts)
    for file in wanted:
        amount.total += file["size"]
        finished = _blob_size(blobs_dir / file["oid"])
        if finished is not None:
            amount.downloaded += finished
            amount.shards_completed += 1
        else:
            amount.downloaded += part_sizes.get(file["oid"], 0)
    return amount


def _estimate(amount: _Amount, repo: str, quant: str, parts: list[tuple[str, int]], quants: list[dict[str, Any]]) -> None:
    amount.downloaded = sum(size for _, size in parts)
    partial = next((q for q in quants if q.get("id") == quant and q.get("downloaded") and not q.get("complete")), None)
    if partial:
        amount.downloaded += int(float(partial.get("size_gb") or 0.0) * 1024**3)
    amount.total = max(amount.downloaded, int(dc._resolve_quant_footprint_gb(quant, quants, repo) * 1024**3))
    amount.estimated = True


def _speed(repo: str, quant: str, downloaded: int) -> float:
    if (repo, quant) not in _meters:
        _meters.clear()
        _meters[repo, quant] = SpeedMeter()
    meter = _meters[repo, quant]
    speed = meter.rate(downloaded)
    meter.add(downloaded)
    return speed


def _summary(quant: str, amount: _Amount, percent: float, speed: float, eta: int | None) -> str:
    shard = ""
    if amount.shards_total > 1:
        shard = f" (shard {min(amount.shards_total, amount.shards_completed + 1)}/{amount.shards_total})"
    about = "~" if amount.estimated else ""
    parts = [f"Downloading {quant}{shard}: {format_size(amount.downloaded)} / {about}{format_size(amount.total)} ({percent:.1f}%)"]
    if speed > 0:
        parts.append(_format_speed(speed))
    if eta is not None:
        parts.append(f"ETA {_format_eta(eta)}")
    return " · ".join(parts)


def _answer(repo: str, quant: str, amount: _Amount, **fields: Any) -> dict[str, Any]:
    return {
        "active": False,
        "model_repo": repo,
        "quant": quant,
        "downloaded_bytes": amount.downloaded,
        "total_bytes": amount.total,
        "total_estimated": amount.estimated,
        "percent": 0.0,
        "speed_bps": 0.0,
        "eta_seconds": None,
        "current_file": amount.current_file,
        "active_oid": None,
        "shards_completed": amount.shards_completed,
        "shards_total": amount.shards_total,
        "summary": "",
        **fields,
    }


async def get_download_progress(
    models_dir: Path | None = None,
    model_repo: str | None = None,
    active_quant: str | None = None,
    models_catalog: dict[str, Any] | None = None,
    skip_oids: Collection[str] = (),
) -> dict[str, Any]:
    cfg = get_runtime_config()
    repo = (model_repo if model_repo is not None else cfg["model_repo"]).strip()
    quant = (active_quant if active_quant is not None else cfg["model_quant"]).strip()
    models_dir = dc.resolve_models_dir(models_dir)
    if not repo:
        return _answer(repo, quant, _Amount())

    blobs_dir = dc._repo_cache_dir(models_dir, repo) / "blobs"
    parts = await asyncio.to_thread(_active_parts, blobs_dir, skip_oids)
    if not parts:
        return _answer(repo, quant, _Amount())

    amount = _measure(await _repo_files(repo) or [], repo, quant, parts, blobs_dir)
    if amount.total <= 0:
        if isinstance(models_catalog, dict):
            quants = list(models_catalog.get("quants") or [])
        else:
            quants = dc.list_model_quants(models_dir=models_dir, model_repo=repo, active_quant=quant)
        _estimate(amount, repo, quant, parts, quants)

    percent = round(min(100.0, amount.downloaded / amount.total * 100.0), 1) if amount.total > 0 else 0.0
    speed = _speed(repo, quant, amount.downloaded)
    eta = int((amount.total - amount.downloaded) / speed) if speed > 0 and amount.total > amount.downloaded else None
    return _answer(
        repo,
        quant,
        amount,
        active=True,
        percent=percent,
        speed_bps=round(speed, 1),
        eta_seconds=eta,
        active_oid=parts[0][0],
        summary=_summary(quant, amount, percent, speed, eta),
    )
