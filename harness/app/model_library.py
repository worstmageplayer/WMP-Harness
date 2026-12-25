import asyncio
import hashlib
import json
import os
import re
import shutil
import tempfile
import time
from collections import deque
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import httpx
import psutil

from . import docker_control as dc
from . import system_monitor
from .config import DATA_DIR, get_env

PROFILES_FILE = DATA_DIR / "models.json"
HF_BASE = "https://huggingface.co"
_DISK_MARGIN_BYTES = 1024**3
_OS_RESERVE_GB = 5.0
_CHUNK = 1 << 20
_SPEED_WINDOW_S = 15.0
_RETRY_WAITS_S = (1.0, 3.0, 10.0, 30.0, 60.0)
_RETRY_STATUSES = {408, 429, 500, 502, 503, 504}
_HF_HOSTS = {"huggingface.co", "www.huggingface.co", "hf.co"}
_REPO_PART_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

VISION = "mmproj"
_VISION_ORDER = ("f16", "bf16")

_info_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_INFO_TTL_S = 600.0


class LibraryError(ValueError):
    pass


class _TryAgain(LibraryError):
    pass


def _key(repo: str) -> str:
    return repo.strip().lower()


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".models.tmp.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _read_profiles(path: Path) -> dict[str, dict[str, Any]] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return {k: v for k, v in data.items() if isinstance(v, dict) and v.get("repo")}


def _backup_file() -> Path:
    return PROFILES_FILE.with_name(PROFILES_FILE.name + ".bak")


def _save_profiles(profiles: dict[str, dict[str, Any]]) -> None:
    if PROFILES_FILE.is_file():
        damaged = _read_profiles(PROFILES_FILE) is None
        target = PROFILES_FILE.with_name(f"{PROFILES_FILE.name}.damaged") if damaged else _backup_file()
        shutil.copyfile(PROFILES_FILE, target)
    _atomic_write_json(PROFILES_FILE, profiles)


def load_profiles() -> dict[str, dict[str, Any]]:
    if PROFILES_FILE.is_file():
        profiles = _read_profiles(PROFILES_FILE)
        return profiles if profiles is not None else _read_profiles(_backup_file()) or {}
    env = dc.read_env_settings()
    repo = str(env.get("MODEL_REPO") or "").strip()
    profiles: dict[str, dict[str, Any]] = {}
    if repo:
        profiles[_key(repo)] = {
            "repo": repo,
            "alias": str(env.get("MODEL_ALIAS") or dc.derive_model_alias(repo)),
            "extra_args": str(env.get("LLAMA_EXTRA_ARGS") or ""),
        }
    return profiles


def get_profile(repo: str) -> dict[str, Any]:
    prof = load_profiles().get(_key(repo))
    if prof:
        return prof
    return {"repo": repo, "alias": dc.derive_model_alias(repo), "extra_args": ""}


def _update_profile(repo: str, **fields: Any) -> dict[str, Any]:
    profiles = load_profiles()
    prof = dict(profiles.get(_key(repo)) or {"repo": repo, "alias": dc.derive_model_alias(repo), "extra_args": ""})
    for name, value in fields.items():
        if value is None:
            prof.pop(name, None)
        else:
            prof[name] = value
    profiles[_key(repo)] = prof
    _save_profiles(profiles)
    return prof


def set_extra_args(repo: str, extra_args: str) -> dict[str, Any]:
    repo = dc.validate_repo_name(repo)
    cleaned = dc.validate_extra_args(extra_args.strip())
    prof = _update_profile(repo, extra_args=cleaned)
    env = dc.read_env_settings()
    active = _key(str(env.get("MODEL_REPO") or "")) == _key(repo)
    if active:
        dc.write_env_settings({"LLAMA_EXTRA_ARGS": cleaned})
    return {"repo": prof["repo"], "extra_args": cleaned, "active": active}


def _is_active(repo: str) -> bool:
    return _key(str(dc.read_env_settings().get("MODEL_REPO") or "")) == _key(repo)


def _pending(repo: str) -> dict[str, Any]:
    prof = load_profiles().get(_key(repo)) or {}
    pending = prof.get("pending")
    return pending if isinstance(pending, dict) else {}


def _set_pending(repo: str, quant: str, manifest: dict[str, Any] | None) -> None:
    pending = dict(_pending(repo))
    if manifest is None:
        pending.pop(quant, None)
    else:
        pending[quant] = manifest
    _update_profile(repo, pending=pending or None)


def pending_oids(repo: str) -> set[str]:
    return {f["oid"] for manifest in _pending(repo).values() for f in manifest.get("files") or []}


def is_pending(repo: str, quant: str) -> bool:
    return quant in _pending(repo)


def parse_repo_ref(text: Any) -> str:
    if not isinstance(text, str) or not text.strip():
        raise LibraryError("Paste a Hugging Face link or owner/repo")
    raw = text.strip()
    if "://" not in raw and raw.split("/", 1)[0].lower() in _HF_HOSTS:
        raw = "https://" + raw
    if "://" in raw:
        url = urlparse(raw)
        if (url.hostname or "").lower() not in _HF_HOSTS:
            raise LibraryError("Not a Hugging Face link")
        parts = [p for p in url.path.split("/") if p]
        if parts and parts[0] in ("models", "api"):
            parts = parts[1:] if parts[0] == "models" else parts[2:]
        if len(parts) < 2:
            raise LibraryError("That link doesn't point to a model repo")
        owner, name = parts[0], parts[1]
    else:
        base = raw.split(":", 1)[0]
        bits = base.split("/")
        if len(bits) != 2:
            raise LibraryError("Use owner/repo or a Hugging Face link")
        owner, name = bits
    if not (_REPO_PART_RE.fullmatch(owner) and _REPO_PART_RE.fullmatch(name)):
        raise LibraryError("That repo name has characters Hugging Face doesn't allow")
    return dc.validate_repo_name(f"{owner}/{name}")


def _hf_headers() -> dict[str, str]:
    headers = {"Accept": "application/json"}
    token = get_env("HF_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


async def _hf_json(client: httpx.AsyncClient, url: str, params: dict[str, str] | None = None) -> Any:
    try:
        resp = await client.get(url, params=params, headers=_hf_headers())
    except httpx.HTTPError as exc:
        raise LibraryError(f"Couldn't reach Hugging Face ({type(exc).__name__})") from exc
    if resp.status_code == 404:
        raise LibraryError("Repo not found on Hugging Face")
    if resp.status_code in (401, 403):
        raise LibraryError("Repo is gated or private. Set HF_TOKEN in .env")
    if resp.status_code != 200:
        raise LibraryError(f"Hugging Face answered HTTP {resp.status_code}")
    try:
        return resp.json()
    except ValueError as exc:
        raise LibraryError("Hugging Face sent an unreadable answer") from exc


def _vision_rank(f: dict[str, Any]) -> tuple[int, int]:
    words = re.split(r"[^a-z0-9]+", f["path"].rsplit("/", 1)[-1].lower())
    rank = next((i for i, name in enumerate(_VISION_ORDER) if name in words), len(_VISION_ORDER))
    return rank, f["size"]


async def fetch_repo_info(repo: str) -> dict[str, Any]:
    now = time.monotonic()
    cached = _info_cache.get(_key(repo))
    if cached and now - cached[0] < _INFO_TTL_S:
        return cached[1]

    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
        meta = await _hf_json(client, f"{HF_BASE}/api/models/{repo}")
        repo_id = str(meta.get("id") or meta.get("modelId") or repo)
        rev = str(meta.get("sha") or "main")
        tree = await _hf_json(
            client,
            f"{HF_BASE}/api/models/{repo_id}/tree/{quote(rev, safe='')}",
            params={"recursive": "true"},
        )

    gguf_info = meta.get("gguf") if isinstance(meta.get("gguf"), dict) else {}
    quants: dict[str, dict[str, Any]] = {}
    vision_files: list[dict[str, Any]] = []
    for item in tree if isinstance(tree, list) else []:
        if not isinstance(item, dict) or item.get("type") != "file":
            continue
        path = str(item.get("path") or "")
        fname = path.rsplit("/", 1)[-1]
        if not fname.lower().endswith(".gguf"):
            continue
        lfs = item.get("lfs") if isinstance(item.get("lfs"), dict) else {}
        oid = str(lfs.get("oid") or item.get("oid") or "").strip()
        if not re.fullmatch(r"[0-9a-f]{40,64}", oid):
            continue
        size = int(lfs.get("size") or item.get("size") or 0)
        if dc._is_mmproj_filename(fname):
            vision_files.append({"path": path, "oid": oid, "size": size})
            continue
        qid = dc._tree_entry_quant_id(path, repo_id)
        try:
            dc.validate_quant_name(qid)
        except ValueError:
            continue
        entry = quants.setdefault(qid, {"id": qid, "files": [], "size_bytes": 0})
        entry["files"].append({"path": path, "oid": oid, "size": size})
        entry["size_bytes"] += size

    for entry in quants.values():
        entry["files"].sort(key=lambda f: f["path"])

    info = {
        "repo": repo_id,
        "rev": rev,
        "arch": str(gguf_info.get("architecture") or "") or None,
        "max_ctx": int(gguf_info.get("context_length") or 0) or None,
        "quants": sorted(quants.values(), key=lambda q: q["size_bytes"]),
        "vision": min(vision_files, key=_vision_rank) if vision_files else None,
    }
    _info_cache[_key(repo)] = (now, info)
    return info


def _disk_free(models_dir: Path) -> int:
    probe = models_dir if models_dir.exists() else models_dir.parent
    try:
        return int(shutil.disk_usage(probe).free)
    except OSError:
        return 0


def _present_bytes(blobs: Path, files: list[dict[str, Any]]) -> int:
    total = 0
    for f in files:
        for cand in (blobs / f["oid"], blobs / f"{f['oid']}.incomplete"):
            try:
                total += min(int(f["size"]), cand.stat().st_size)
                break
            except OSError:
                continue
    return total


async def lookup(ref: str) -> dict[str, Any]:
    repo = parse_repo_ref(ref)
    info = await fetch_repo_info(repo)
    if not info["quants"]:
        raise LibraryError("No GGUF files in that repo")
    repo = info["repo"]
    settings = dc.read_env_settings()
    fit_target = int(settings.get("VRAM_FIT_TARGET_MIB") or 0)
    models_dir = dc.resolve_models_dir()
    gpu, vm, taken, cached = await asyncio.gather(
        system_monitor.get_gpu_telemetry(),
        asyncio.to_thread(psutil.virtual_memory),
        asyncio.to_thread(system_monitor.memory_taken_by_others),
        asyncio.to_thread(dc._discover_hf_cache_quants, models_dir, repo),
    )
    pending = _pending(repo)
    vram_gb = max(0.0, float(gpu.get("vram_total_mib") or 0) - fit_target) / 1024 if gpu.get("available") else 0.0
    budget_gb = vm.total / (1024**3) + vram_gb - _OS_RESERVE_GB
    quants = []
    for q in info["quants"]:
        size_gb = q["size_bytes"] / (1024**3)
        fit = dc.fit_context(size_gb, gpu, float(vm.total), fit_target, model_max=info["max_ctx"], taken=taken)
        fits = size_gb <= budget_gb and fit["raw_max"] >= dc.MIN_CTX
        local = cached.get(q["id"])
        if local and local.get("complete") and q["id"] not in pending:
            state = "ready"
        elif local or q["id"] in pending:
            state = "partial"
        else:
            state = None
        quants.append(
            {
                "id": q["id"],
                "size_bytes": q["size_bytes"],
                "size_gb": round(size_gb, 1),
                "shards": len(q["files"]),
                "max_ctx": fit["raw_max"] if fits else None,
                "state": state,
            }
        )
    prof = get_profile(repo)
    return {
        "repo": repo,
        "alias": prof.get("alias") or dc.derive_model_alias(repo),
        "arch": info["arch"],
        "disk_free_bytes": _disk_free(models_dir),
        "extra_args": prof.get("extra_args") or "",
        "quants": quants,
    }


class _Job:
    def __init__(self, repo: str, quant: str, rev: str, files: list[dict[str, Any]]) -> None:
        self.repo = repo
        self.quant = quant
        self.rev = rev
        self.files = files
        self.total = sum(int(f["size"]) for f in files)
        self.done = 0
        self.finished = 0
        self.error: str | None = None
        self.cancel = asyncio.Event()
        self.task: asyncio.Task[None] | None = None
        self.samples: deque[tuple[float, int]] = deque(maxlen=64)

    def matches(self, repo: str, quant: str) -> bool:
        return _key(self.repo) == _key(repo) and self.quant == quant

    @property
    def running(self) -> bool:
        return self.task is not None and not self.task.done()

    def speed(self) -> float:
        now = time.monotonic()
        while len(self.samples) > 1 and now - self.samples[0][0] > _SPEED_WINDOW_S:
            self.samples.popleft()
        if not self.samples:
            return 0.0
        t0, b0 = self.samples[0]
        return (self.done - b0) / (now - t0) if now - t0 >= 0.5 else 0.0

    def rewind(self) -> None:
        self.done = self.finished
        self.samples.clear()

    def skip(self, size: int) -> None:
        self.done += size
        self.samples.clear()

    def tick(self) -> None:
        now = time.monotonic()
        if not self.samples or now - self.samples[-1][0] >= 0.5:
            self.samples.append((now, self.done))


_job: _Job | None = None
_queue: deque[tuple[str, str]] = deque()


def _is_queued(repo: str, quant: str) -> bool:
    return any(_key(r) == _key(repo) and q == quant for r, q in _queue)


def _unqueue(repo: str, quant: str) -> None:
    for item in [i for i in _queue if _key(i[0]) == _key(repo) and i[1] == quant]:
        _queue.remove(item)


def _begin(repo: str, quant: str, manifest: dict[str, Any]) -> None:
    global _job
    _job = _Job(repo, quant, manifest["rev"], manifest["files"])
    _job.task = asyncio.create_task(_run(_job))


def _start_next() -> None:
    while _queue:
        repo, quant = _queue.popleft()
        manifest = _pending(repo).get(quant)
        if manifest:
            _begin(repo, quant, manifest)
            return


def _reserved_bytes() -> int:
    models_dir = dc.resolve_models_dir()
    total = 0
    if _job is not None and _job.running:
        total += max(0, _job.total - _job.done)
    for repo, quant in _queue:
        files = (_pending(repo).get(quant) or {}).get("files") or []
        blobs = dc._repo_cache_dir(models_dir, repo) / "blobs"
        total += sum(int(f["size"]) for f in files) - _present_bytes(blobs, files)
    return total


def _link(repo_dir: Path, rev: str, path: str, oid: str) -> None:
    link = repo_dir / "snapshots" / rev / path
    link.parent.mkdir(parents=True, exist_ok=True)
    target = os.path.relpath(repo_dir / "blobs" / oid, link.parent)
    if link.is_symlink() or link.exists():
        link.unlink()
    os.symlink(target, link)


def _new_checksum(oid: str, size: int) -> Any:
    return hashlib.sha256() if len(oid) == 64 else hashlib.sha1(b"blob %d\0" % size)


def _checksum_of(part: Path, oid: str, size: int, stop: asyncio.Event) -> Any:
    checksum = _new_checksum(oid, size)
    with open(part, "rb") as fh:
        while not stop.is_set() and (chunk := fh.read(_CHUNK)):
            checksum.update(chunk)
    return checksum


async def _fetch_file(client: httpx.AsyncClient, job: _Job, repo_dir: Path, f: dict[str, Any]) -> bool:
    before = job.done
    failures = 0
    while True:
        try:
            return await _fetch_file_once(client, job, repo_dir, f)
        except (httpx.HTTPError, _TryAgain):
            if job.done > before + _CHUNK:
                failures = 0
            if failures == len(_RETRY_WAITS_S):
                raise
            wait = _RETRY_WAITS_S[failures]
            failures += 1
            before = max(before, job.done)
            job.rewind()
            try:
                await asyncio.wait_for(job.cancel.wait(), timeout=wait)
                return False
            except asyncio.TimeoutError:
                continue


async def _fetch_file_once(client: httpx.AsyncClient, job: _Job, repo_dir: Path, f: dict[str, Any]) -> bool:
    blobs = repo_dir / "blobs"
    blob = blobs / f["oid"]
    size = int(f["size"])
    if blob.is_file() and blob.stat().st_size == size:
        job.skip(size)
        return True
    part = blobs / f"{f['oid']}.incomplete"
    have = part.stat().st_size if part.is_file() else 0
    if have > size:
        part.unlink()
        have = 0
    checksum = _new_checksum(f["oid"], size)
    if have:
        checksum = await asyncio.to_thread(_checksum_of, part, f["oid"], size, job.cancel)
        if job.cancel.is_set():
            return False
    if have < size:
        url = f"{HF_BASE}/{job.repo}/resolve/{quote(job.rev, safe='')}/{quote(f['path'])}"
        headers = _hf_headers()
        headers.pop("Accept", None)
        if have:
            headers["Range"] = f"bytes={have}-"
        async with client.stream("GET", url, headers=headers) as resp:
            if resp.status_code == 200 and have:
                have = 0
                checksum = _new_checksum(f["oid"], size)
            elif resp.status_code in _RETRY_STATUSES:
                raise _TryAgain(f"Download failed: HTTP {resp.status_code}")
            elif resp.status_code not in (200, 206):
                raise LibraryError(f"Download failed: HTTP {resp.status_code}")
            job.skip(have)
            with open(part, "ab" if have else "wb") as fh:
                async for chunk in resp.aiter_bytes(_CHUNK):
                    if job.cancel.is_set():
                        return False
                    await asyncio.to_thread(checksum.update, chunk)
                    fh.write(chunk)
                    job.done += len(chunk)
                    job.tick()
    else:
        job.skip(have)
    if part.stat().st_size != size or checksum.hexdigest() != f["oid"]:
        part.unlink()
        raise LibraryError(f"{f['path']} arrived damaged. Download it again")
    os.replace(part, blob)
    return True


async def _run(job: _Job) -> None:
    repo_dir = dc._repo_cache_dir(dc.resolve_models_dir(), job.repo)
    (repo_dir / "blobs").mkdir(parents=True, exist_ok=True)
    try:
        timeout = httpx.Timeout(30.0, read=120.0)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            for f in job.files:
                if not await _fetch_file(client, job, repo_dir, f):
                    return
                job.finished += int(f["size"])
                _link(repo_dir, job.rev, f["path"], f["oid"])
        refs = repo_dir / "refs"
        refs.mkdir(parents=True, exist_ok=True)
        (refs / "main").write_text(job.rev, encoding="utf-8")
        _set_pending(job.repo, job.quant, None)
        if job.quant == VISION:
            _apply_vision(job.repo)
    except (OSError, httpx.HTTPError, LibraryError) as exc:
        job.error = str(exc) or type(exc).__name__
    finally:
        if _job is job:
            _start_next()


async def start_download(repo: str, quant: str, extra_args: str | None = None) -> dict[str, Any]:
    repo = dc.validate_repo_name(repo)
    quant = dc.validate_quant_name(quant)
    if extra_args is not None:
        extra_args = dc.validate_extra_args(extra_args.strip())
    busy = _job is not None and _job.running
    if (busy and _job.matches(repo, quant)) or _is_queued(repo, quant):
        return {"ok": True}

    manifest = _pending(repo).get(quant)
    if not manifest:
        info = await fetch_repo_info(repo)
        if quant == VISION:
            files = [info["vision"]] if info["vision"] else []
        else:
            files = next((q["files"] for q in info["quants"] if q["id"] == quant), [])
        if not files:
            raise LibraryError("This model's repo has no vision file" if quant == VISION else f"{quant} isn't in {repo}")
        repo = info["repo"]
        manifest = {"rev": info["rev"], "files": files}

    models_dir = dc.resolve_models_dir()
    blobs = dc._repo_cache_dir(models_dir, repo) / "blobs"
    total = sum(int(f["size"]) for f in manifest["files"])
    needed = total - _present_bytes(blobs, manifest["files"])
    free = _disk_free(models_dir) - _reserved_bytes()
    if needed + _DISK_MARGIN_BYTES > free:
        raise LibraryError(f"Not enough disk: needs {dc._format_gb(needed)}, {dc._format_gb(max(0, free))} free")

    models_dir.mkdir(parents=True, exist_ok=True)
    fields: dict[str, Any] = {}
    if extra_args is not None:
        fields["extra_args"] = extra_args
    _update_profile(repo, **fields)
    _set_pending(repo, quant, manifest)
    if _job is not None and _job.running:
        _queue.append((repo, quant))
    else:
        _begin(repo, quant, manifest)
    return {"ok": True, "repo": repo, "quant": quant}


async def pause_download(repo: str, quant: str) -> dict[str, Any]:
    _unqueue(repo, quant)
    job = _job
    if job is None or not job.matches(repo, quant) or not job.running:
        return {"ok": True}
    job.cancel.set()
    if job.task is not None:
        try:
            await asyncio.wait_for(asyncio.shield(job.task), timeout=10.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            job.task.cancel()
    return {"ok": True}


def _remaining_blob_refs(repo_dir: Path) -> set[str]:
    refs: set[str] = set()
    snaps = repo_dir / "snapshots"
    if not snaps.is_dir():
        return refs
    for link in snaps.rglob("*"):
        if link.is_symlink():
            refs.add(Path(os.readlink(link)).name)
    return refs


def _has_gguf(repo_dir: Path) -> bool:
    snaps = repo_dir / "snapshots"
    return snaps.is_dir() and any(
        p.name.lower().endswith(".gguf") and not dc._is_mmproj_filename(p.name) for p in snaps.rglob("*")
    )


async def delete_quant(repo: str, quant: str) -> dict[str, Any]:
    repo = dc.validate_repo_name(repo)
    quant = dc.validate_quant_name(quant)
    env = dc.read_env_settings()
    if _key(str(env.get("MODEL_REPO") or "")) == _key(repo) and env.get("MODEL_QUANT") == quant:
        raise LibraryError("That's the active model. Start another one first")
    await pause_download(repo, quant)

    models_dir = dc.resolve_models_dir().resolve()
    repo_dir = dc._repo_cache_dir(models_dir, repo)
    if repo_dir.resolve().parent != models_dir:
        raise LibraryError("Refusing to delete outside ./models")

    def _delete() -> None:
        before = _remaining_blob_refs(repo_dir)
        snaps = repo_dir / "snapshots"
        if snaps.is_dir():
            for snap in snaps.iterdir():
                if not snap.is_dir():
                    continue
                for path in dc.quant_files(snap, repo).get(quant, []):
                    path.unlink()
                    for folder in path.parents:
                        if folder == snap or any(folder.iterdir()):
                            break
                        folder.rmdir()
        after = _remaining_blob_refs(repo_dir)
        blobs = repo_dir / "blobs"
        manifest = _pending(repo).get(quant) or {}
        gone = (before - after) | {f["oid"] for f in manifest.get("files", [])} - after
        for oid in gone:
            for cand in (blobs / oid, blobs / f"{oid}.incomplete", blobs / f"{oid}.downloadInProgress"):
                if cand.is_file():
                    cand.unlink()
        _set_pending(repo, quant, None)

    def _delete_leftovers() -> None:
        if repo_dir.is_dir() and not _has_gguf(repo_dir):
            shutil.rmtree(repo_dir)

    await asyncio.to_thread(_delete)
    if not _has_gguf(repo_dir) and not set(_pending(repo)) - {VISION}:
        await pause_download(repo, VISION)
        _set_pending(repo, VISION, None)
        _update_profile(repo, vision=None)
        await asyncio.to_thread(_delete_leftovers)
    return {"ok": True}


def vision_file_for(repo: str) -> str:
    models_dir = dc.resolve_models_dir()
    snaps = dc._repo_cache_dir(models_dir, repo) / "snapshots"
    if not snaps.is_dir():
        return ""
    found = [
        {"path": p.relative_to(models_dir).as_posix(), "size": p.stat().st_size}
        for p in snaps.rglob("*.gguf")
        if dc._is_mmproj_filename(p.name) and p.is_file()
    ]
    for f in sorted(found, key=_vision_rank):
        try:
            return dc.validate_model_file(f["path"], "MMPROJ_FILE")
        except ValueError:
            continue
    return ""


def _wanted_vision_file(repo: str) -> str:
    return vision_file_for(repo) if get_profile(repo).get("vision") else ""


def _apply_vision(repo: str) -> None:
    if _is_active(repo):
        dc.write_env_settings({"MMPROJ_FILE": _wanted_vision_file(repo)})


def server_choices(repo: str) -> dict[str, str]:
    if not PROFILES_FILE.is_file():
        return {}
    return {"LLAMA_EXTRA_ARGS": get_profile(repo).get("extra_args") or "", "MMPROJ_FILE": _wanted_vision_file(repo)}


async def set_vision(repo: str, enabled: bool) -> dict[str, Any]:
    repo = dc.validate_repo_name(repo)
    if enabled:
        if not await asyncio.to_thread(vision_file_for, repo):
            await start_download(repo, VISION)
        _update_profile(repo, vision=True)
    else:
        await pause_download(repo, VISION)
        _update_profile(repo, vision=None)
    await asyncio.to_thread(_apply_vision, repo)
    return {"repo": repo, "enabled": enabled, "active": _is_active(repo)}


def _vision_row(repo: str, prof: dict[str, Any]) -> dict[str, Any]:
    manifest = (prof.get("pending") or {}).get(VISION)
    row: dict[str, Any] = {
        "enabled": bool(prof.get("vision")),
        "auto": _is_active(repo) and not dc.read_env_settings()["MODEL_FILE"],
        "state": None,
        "percent": None,
        "speed_bps": 0.0,
        "error": None,
    }
    if manifest:
        job = _job if _job is not None and _job.matches(repo, VISION) else None
        total = sum(int(f["size"]) for f in manifest["files"])
        if _is_queued(repo, VISION):
            row["state"] = "queued"
        elif job is not None and job.running:
            row["state"] = "downloading"
            row["speed_bps"] = round(job.speed(), 1)
        else:
            row["state"] = "partial"
            row["error"] = job.error if job is not None else None
        done = _present_bytes(dc._repo_cache_dir(dc.resolve_models_dir(), repo) / "blobs", manifest["files"])
        row["percent"] = round(100.0 * done / total, 1) if total else 0.0
    elif vision_file_for(repo):
        row["state"] = "ready"
    return row


def model_file_for(repo: str, quant: str) -> str:
    models_dir = dc.resolve_models_dir()
    cached = dc._discover_hf_cache_quants(models_dir, repo).get(quant)
    if not cached or not cached.get("complete"):
        return ""
    repo_dir = dc._repo_cache_dir(models_dir, repo)
    snaps = repo_dir / "snapshots"
    preferred = ""
    refs_main = repo_dir / "refs" / "main"
    if refs_main.is_file():
        preferred = refs_main.read_text(encoding="utf-8", errors="replace").strip()
    snap_dirs = sorted((p for p in snaps.iterdir() if p.is_dir()), key=lambda p: p.name != preferred)
    for snap in snap_dirs:
        files = [f for f in dc.quant_files(snap, repo).get(quant, []) if f.name.lower().endswith(".gguf") and f.exists()]
        if files:
            first = sorted(files, key=lambda f: f.name)[0]
            try:
                return dc.validate_model_file(first.relative_to(models_dir).as_posix())
            except ValueError:
                return ""
    return ""


async def switch(repo: str, quant: str) -> dict[str, Any]:
    repo = dc.validate_repo_name(repo)
    quant = dc.validate_quant_name(quant)
    if quant in _pending(repo):
        raise LibraryError("Finish the download first")
    prof = get_profile(repo)
    model_file = await asyncio.to_thread(model_file_for, repo, quant)
    _update_profile(repo)
    return await dc.switch_model(
        quant=quant,
        model_repo=repo,
        model_alias=prof.get("alias"),
        extra_args=prof.get("extra_args") or "",
        model_file=model_file,
        mmproj_file=await asyncio.to_thread(_wanted_vision_file, repo),
    )


def library_rows(catalog: dict[str, Any]) -> list[dict[str, Any]]:
    profiles = load_profiles()
    models_dir = dc.resolve_models_dir()
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    vision: dict[str, dict[str, Any]] = {}

    def add(repo: str, quant: str, q: dict[str, Any] | None) -> None:
        prof = profiles.get(_key(repo)) or {}
        pending = (prof.get("pending") or {}).get(quant)
        job = _job if _job is not None and _job.matches(repo, quant) else None
        q = q or {}
        row: dict[str, Any] = {
            "repo": repo,
            "alias": prof.get("alias") or dc.derive_model_alias(repo),
            "quant": quant,
            "extra_args": prof.get("extra_args") or "",
            "active": bool(q.get("active")),
            "size_bytes": int(float(q.get("size_gb") or q.get("est_gb") or 0) * 1024**3),
            "done_bytes": 0,
            "percent": None,
            "speed_bps": 0.0,
            "eta_seconds": None,
            "error": None,
            "vision": vision.setdefault(_key(repo), _vision_row(repo, prof)),
        }
        if pending:
            files = pending.get("files") or []
            total = sum(int(f["size"]) for f in files)
            if _is_queued(repo, quant):
                done = _present_bytes(dc._repo_cache_dir(models_dir, repo) / "blobs", files)
                row["state"] = "queued"
            elif job is not None and job.running:
                done, row["state"] = job.done, "downloading"
                row["speed_bps"] = round(job.speed(), 1)
                if row["speed_bps"] > 0:
                    row["eta_seconds"] = int((total - done) / row["speed_bps"])
            else:
                done = _present_bytes(dc._repo_cache_dir(models_dir, repo) / "blobs", files)
                row["state"] = "partial"
                row["error"] = job.error if job is not None else None
            row["size_bytes"], row["done_bytes"] = total, done
            row["percent"] = round(100.0 * done / total, 1) if total else 0.0
        elif q.get("downloaded") and not q.get("complete"):
            row["state"] = "partial"
        elif q.get("complete"):
            row["state"] = "ready"
        else:
            row["state"] = "missing"
        rows.append(row)
        seen.add((_key(repo), quant))

    for entry in catalog.get("repos") or []:
        pending = ((profiles.get(_key(entry["repo"])) or {}).get("pending")) or {}
        for q in entry.get("quants") or []:
            if q.get("downloaded") or q.get("active") or q["id"] in pending:
                add(entry["repo"], q["id"], q)
    for prof in profiles.values():
        for quant in prof.get("pending") or {}:
            if quant != VISION and (_key(prof["repo"]), quant) not in seen:
                add(prof["repo"], quant, None)
    return rows
