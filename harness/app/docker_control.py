import asyncio
from collections import deque
import json
import os
import re
import secrets
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncGenerator, Awaitable, Callable, Collection

import httpx
import psutil

from . import gguf_meta, system_monitor
from .config import (
    DEFAULTS,
    ENV_EXAMPLE_FILE,
    ENV_FILE,
    PROJECT_ROOT,
    get_env,
    get_runtime_config,
    parse_env_file,
)

CONTAINER_NAME = "wmp-llama-server"
SERVICE_NAME = "llama-server"

SAFE_SETTINGS_KEYS: tuple[str, ...] = (
    "MODEL_QUANT",
    "CTX_SIZE",
    "VRAM_FIT_TARGET_MIB",
    "CPU_THREADS",
    "MODEL_ALIAS",
    "MODEL_REPO",
    "IDLE_STOP_MINUTES",
    "LLAMA_EXTRA_ARGS",
    "MODEL_FILE",
    "MMPROJ_FILE",
)

_INT_SETTING_BOUNDS: dict[str, tuple[int, int]] = {
    "CTX_SIZE": (1024, 10_485_760),
    "VRAM_FIT_TARGET_MIB": (0, 65536),
    "CPU_THREADS": (1, 256),
    "IDLE_STOP_MINUTES": (0, 1440),
}

REPO_CURATED_QUANTS: dict[str, tuple[dict[str, Any], ...]] = {
    "unsloth/qwen4-35b-a3b-gguf": (
        {
            "id": "UD-Q3_K_XL",
            "label": "UD-Q3_K_XL",
            "note": "Default balanced",
            "est_gb": 29.0,
        },
        {
            "id": "UD-IQ4_XS",
            "label": "UD-IQ4_XS",
            "note": "Higher quality",
            "est_gb": 33.0,
        },
        {
            "id": "UD-Q4_K_XL",
            "label": "UD-Q4_K_XL",
            "note": "Max quality (XL)",
            "est_gb": 36.0,
        },
        {
            "id": "UD-IQ2_XXS",
            "label": "UD-IQ2_XXS",
            "note": "Max headroom",
            "est_gb": 22.0,
        },
    ),
}


def get_curated_quants_for_repo(model_repo: str) -> tuple[dict[str, Any], ...]:
    return REPO_CURATED_QUANTS.get((model_repo or "").strip().lower(), ())


_QUANT_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_REPO_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
_EXTRA_ARGS_RE = re.compile(r"^[A-Za-z0-9._:=,/+\-\s]{0,512}$")
_MODEL_FILE_RE = re.compile(r"^[A-Za-z0-9._/+\-]+$")
_SHARD_RE = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.IGNORECASE)
_QUANT_TAIL_RE = re.compile(r"(?:^|[-_.])((?:UD-)?(?:(?:I|T)?Q\d[A-Z0-9_]*|B?F16|F32|F64))$", re.IGNORECASE)
_ANY_SHARD_SUFFIX_RE = re.compile(r"-\d{4,5}-of-\d{4,5}$", re.IGNORECASE)

_DOCKER_UNAVAILABLE_PATTERNS = (
    "cannot connect to the docker daemon",
    "failed to connect to the docker api",
    "is the docker daemon running",
    "permission denied while trying to connect",
    "dial unix",
    "executable file not found",
)


async def _run_cmd(*args: str, timeout: float = 30.0) -> tuple[int, str, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            cwd=str(PROJECT_ROOT),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError:
        return 127, "", f"Command not found: {args[0]}"
    except Exception as exc:
        return 1, "", str(exc)

    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            proc.kill()
            await proc.communicate()
        except Exception:
            pass
        return 124, "", f"Command timed out after {timeout:.0f}s: {' '.join(args)}"

    return (
        int(proc.returncode or 0),
        stdout_b.decode("utf-8", errors="replace").strip(),
        stderr_b.decode("utf-8", errors="replace").strip(),
    )


def _format_uptime(started_at: str) -> str:
    if not started_at or started_at.startswith("0001-"):
        return "running"
    try:
        cleaned = re.sub(r"\.\d+Z$", "+00:00", started_at)
        if cleaned.endswith("Z"):
            cleaned = cleaned[:-1] + "+00:00"
        dt = datetime.fromisoformat(cleaned)
        secs = max(0, int((datetime.now(timezone.utc) - dt.astimezone(timezone.utc)).total_seconds()))
        if secs < 60:
            return f"Up {secs}s"
        mins, rem_s = divmod(secs, 60)
        if mins < 60:
            return f"Up {mins}m {rem_s}s"
        hours, rem_m = divmod(mins, 60)
        if hours < 24:
            return f"Up {hours}h {rem_m}m"
        days, rem_h = divmod(hours, 24)
        return f"Up {days}d {rem_h}h"
    except Exception:
        return "running"


def _is_docker_unavailable(rc: int, stderr: str) -> bool:
    if rc == 127:
        return True
    low = stderr.lower()
    return any(pat in low for pat in _DOCKER_UNAVAILABLE_PATTERNS)


def _status_dict(
    state: str,
    running: bool,
    available: bool,
    status_text: str,
    detail: str,
    image: Any = None,
    container_id: str | None = None,
    started_at: Any = None,
    failed: bool = False,
) -> dict[str, Any]:
    return {
        "failed": failed,
        "state": state,
        "running": running,
        "available": available,
        "status_text": status_text,
        "detail": detail,
        "image": image,
        "container_id": container_id,
        "started_at": started_at,
    }


_SHUT_DOWN_CODES = (137, 143, 255)


async def get_container_status() -> dict[str, Any]:
    rc, stdout, stderr = await _run_cmd(
        "docker",
        "inspect",
        "--format",
        "{{json .}}",
        CONTAINER_NAME,
        timeout=5.0,
    )

    if rc != 0:
        if _is_docker_unavailable(rc, stderr):
            return _status_dict("docker_unavailable", False, False, "Docker daemon unavailable", stderr or "Cannot reach Docker daemon.")
        low = stderr.lower()
        if "no such object" in low or "no such container" in low:
            return _status_dict("not_created", False, True, "Stopped (not created)", "llama-server container is not running.")
        return _status_dict("docker_unavailable", False, False, "Docker check failed", stderr or f"docker inspect exited with code {rc}")

    try:
        data = json.loads(stdout)
    except json.JSONDecodeError:
        return _status_dict("docker_unavailable", False, False, "Invalid docker inspect output", stdout[:200])

    st = data.get("State") or {}
    raw_status = str(st.get("Status") or "unknown").lower()
    started_at = st.get("StartedAt")
    exit_code = st.get("ExitCode")

    shut_down = exit_code in _SHUT_DOWN_CODES and not data.get("RestartCount")
    failed = raw_status == "restarting" or (raw_status == "exited" and bool(exit_code) and not shut_down)

    if raw_status == "running":
        status_text = _format_uptime(str(started_at or ""))
    elif raw_status == "exited":
        status_text = f"Exited ({exit_code})" if exit_code is not None else "Exited"
    elif raw_status == "restarting":
        status_text = "Restarting..."
    elif raw_status == "created":
        status_text = "Created (not started)"
    else:
        status_text = raw_status.capitalize()

    return _status_dict(
        raw_status,
        bool(st.get("Running", False)),
        True,
        status_text,
        status_text,
        image=(data.get("Config") or {}).get("Image"),
        container_id=str(data.get("Id") or "")[:12] or None,
        started_at=started_at,
        failed=failed,
    )


async def _action_result(action: str, rc: int, stdout: str, stderr: str) -> dict[str, Any]:
    return {
        "ok": rc == 0,
        "action": action,
        "exit_code": rc,
        "stdout": stdout,
        "stderr": stderr,
        "status": await get_container_status(),
    }


_image_task: asyncio.Task[None] | None = None
_image_error = ""


def image_download() -> dict[str, Any]:
    return {"active": _image_task is not None and not _image_task.done(), "error": _image_error}


async def cancel_image_download() -> None:
    global _image_error
    _image_error = ""
    if _image_task is not None and not _image_task.done():
        _image_task.cancel()
        await asyncio.wait({_image_task})


async def _image_missing() -> bool:
    rc, stdout, _ = await _run_cmd("docker", "compose", "config", "--images", timeout=15.0)
    image = next(iter(stdout.split()), "")
    if rc != 0 or not image:
        return False
    rc, _, stderr = await _run_cmd("docker", "image", "inspect", "--format", "{{.Id}}", image, timeout=15.0)
    return rc != 0 and "no such image" in stderr.lower()


async def _pull_image() -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        "docker",
        "compose",
        "pull",
        SERVICE_NAME,
        cwd=str(PROJECT_ROOT),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, stderr_b = await proc.communicate()
    except asyncio.CancelledError:
        proc.terminate()
        await proc.wait()
        raise
    return int(proc.returncode or 0), stderr_b.decode("utf-8", errors="replace").strip()


async def _download_image_then_start() -> None:
    global _image_error
    try:
        rc, stderr = await _pull_image()
        if rc == 0:
            rc, _, stderr = await _run_cmd("docker", "compose", "up", "-d", SERVICE_NAME, timeout=120.0)
    except OSError as exc:
        rc, stderr = 1, str(exc)
    if rc != 0:
        _image_error = (stderr.splitlines() or ["the Docker image could not be downloaded"])[-1][:300]


async def _up(action: str, *flags: str) -> dict[str, Any]:
    global _image_task, _image_error
    (PROJECT_ROOT / "models").mkdir(parents=True, exist_ok=True)
    if not image_download()["active"]:
        _image_error = ""
        if not await _image_missing():
            rc, stdout, stderr = await _run_cmd("docker", "compose", "up", "-d", *flags, SERVICE_NAME, timeout=120.0)
            return await _action_result(action, rc, stdout, stderr)
        if not image_download()["active"]:
            _image_task = asyncio.create_task(_download_image_then_start())
    return {**await _action_result(action, 0, "", ""), "downloading_image": True}


async def start_llama() -> dict[str, Any]:
    return await _up("start")


async def stop_llama() -> dict[str, Any]:
    await cancel_image_download()
    # rm -sf stops and removes only llama-server, guaranteeing immediate GPU VRAM release
    rc, stdout, stderr = await _run_cmd("docker", "compose", "rm", "-sf", SERVICE_NAME, timeout=45.0)
    if rc != 0 and not _is_docker_unavailable(rc, stderr):
        rc, stdout, stderr = await _run_cmd("docker", "compose", "stop", SERVICE_NAME, timeout=30.0)
    return await _action_result("stop", rc, stdout, stderr)


async def restart_llama() -> dict[str, Any]:
    return await _up("restart", "--force-recreate")


_LONG_LOG_LINE = 65536


def _log_text(line: bytes) -> str:
    return line.rstrip(b"\r").rsplit(b"\r", 1)[-1].decode("utf-8", errors="replace")


async def _log_lines(stream: asyncio.StreamReader) -> AsyncGenerator[str, None]:
    pending = b""
    while chunk := await stream.read(_LONG_LOG_LINE):
        *lines, pending = (pending + chunk).split(b"\n")
        for line in lines:
            yield _log_text(line)
        if len(pending) >= _LONG_LOG_LINE:
            yield _log_text(pending)
            pending = b""
    if pending:
        yield _log_text(pending)


async def stream_llama_logs(
    tail: int = 200,
    get_progress: Callable[[], Awaitable[dict[str, Any]]] | None = None,
) -> AsyncGenerator[str, None]:
    get_progress = get_progress or get_download_progress
    tail = max(1, min(int(tail or 200), 2000))
    status = await get_container_status()
    if not status.get("available"):
        yield f"[harness] Docker is unavailable: {status.get('detail', 'cannot connect to daemon')}"
        return
    if status.get("state") == "not_created":
        yield f"[harness] Container '{CONTAINER_NAME}' is not created yet. Click Start to launch llama-server."
        return

    proc: asyncio.subprocess.Process | None = None
    reader_task: asyncio.Task[None] | None = None
    progress_task: asyncio.Task[None] | None = None
    try:
        proc = await asyncio.create_subprocess_exec(
            "docker",
            "logs",
            "-f",
            "--tail",
            str(tail),
            CONTAINER_NAME,
            cwd=str(PROJECT_ROOT),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        assert proc.stdout is not None
        queue: asyncio.Queue[str | None] = asyncio.Queue()

        async def _read_stdout() -> None:
            try:
                assert proc is not None and proc.stdout is not None
                async for line in _log_lines(proc.stdout):
                    await queue.put(line)
            finally:
                await queue.put(None)

        async def _poll_download_progress() -> None:
            last_emitted_bytes: int | None = None
            last_emitted_oid: str | None = None
            # Give initial tailed docker logs a brief moment to flush first
            await asyncio.sleep(0.4)
            while True:
                try:
                    prog = await get_progress()
                except Exception:
                    prog = None
                if prog and prog.get("active"):
                    cur_bytes = int(prog.get("downloaded_bytes") or 0)
                    cur_oid = str(prog.get("active_oid") or "")
                    if cur_bytes != last_emitted_bytes or cur_oid != last_emitted_oid:
                        last_emitted_bytes = cur_bytes
                        last_emitted_oid = cur_oid
                        await queue.put(f"[harness] {prog['summary']}")
                else:
                    last_emitted_bytes = None
                    last_emitted_oid = None
                await asyncio.sleep(3.0)

        reader_task = asyncio.create_task(_read_stdout())
        progress_task = asyncio.create_task(_poll_download_progress())

        while True:
            item = await queue.get()
            if item is None:
                break
            yield item
    except FileNotFoundError:
        yield "[harness] docker CLI not found on PATH."
    except Exception as exc:
        yield f"[harness] Log stream error: {exc}"
    finally:
        for task in (progress_task, reader_task):
            if task is not None and not task.done():
                task.cancel()
        for task in (progress_task, reader_task):
            if task is not None:
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
        if proc is not None and proc.returncode is None:
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                    await proc.wait()
                except Exception:
                    pass


def read_env_settings() -> dict[str, Any]:
    raw_env = parse_env_file(ENV_FILE) if ENV_FILE.is_file() else parse_env_file(ENV_EXAMPLE_FILE)
    settings: dict[str, Any] = {}
    for key in SAFE_SETTINGS_KEYS:
        if key in ("LLAMA_EXTRA_ARGS", "MODEL_FILE", "MMPROJ_FILE"):
            val = raw_env[key] if key in raw_env else DEFAULTS[key]
            settings[key] = val
            continue
        val = raw_env.get(key)
        if val is None or val == "":
            val = DEFAULTS[key]
        if key in _INT_SETTING_BOUNDS:
            try:
                settings[key] = int(val)
            except ValueError:
                settings[key] = int(DEFAULTS[key])
        else:
            settings[key] = val

    hf_token = raw_env.get("HF_TOKEN", "").strip() or os.getenv("HF_TOKEN", "").strip()
    settings["has_hf_token"] = bool(hf_token)
    return settings


def validate_repo_name(repo: Any) -> str:
    """Validate MODEL_REPO strictly as <owner>/<repo> without traversal or whitespace."""
    if not isinstance(repo, str):
        raise ValueError("model_repo must be a string")
    cleaned = repo.strip()
    if not cleaned:
        raise ValueError("model_repo cannot be empty")
    if len(cleaned) > 200:
        raise ValueError("model_repo is too long (max 200 characters)")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError("model_repo contains invalid control characters")
    if any(ch.isspace() for ch in cleaned):
        raise ValueError("model_repo cannot contain whitespace")
    if ".." in cleaned or "\\" in cleaned:
        raise ValueError("model_repo cannot contain traversal sequences or backslashes")
    if not _REPO_NAME_RE.fullmatch(cleaned):
        raise ValueError("model_repo must be formatted as '<owner>/<repo>'")
    return cleaned


def validate_extra_args(args: Any) -> str:
    """Validate LLAMA_EXTRA_ARGS strictly, rejecting shell metacharacters and control chars."""
    if not isinstance(args, str):
        raise ValueError("LLAMA_EXTRA_ARGS must be a string")
    if any(ch in args for ch in ("\n", "\r", "\x00")) or any(ord(ch) < 32 and not ch.isspace() for ch in args):
        raise ValueError("LLAMA_EXTRA_ARGS contains invalid control characters")
    if any(ch in args for ch in (";", "&", "|", "`", "$", "(", ")", "<", ">", "\\", "'", '"')):
        raise ValueError("LLAMA_EXTRA_ARGS contains disallowed shell characters")
    if not _EXTRA_ARGS_RE.fullmatch(args):
        raise ValueError("LLAMA_EXTRA_ARGS contains disallowed characters or exceeds 512 characters")
    return " ".join(args.split())


def validate_model_file(path: Any, key: str = "MODEL_FILE") -> str:
    if not isinstance(path, str):
        raise ValueError(f"{key} must be a string")
    if not path:
        return ""
    if len(path) > 400 or not _MODEL_FILE_RE.fullmatch(path):
        raise ValueError(f"{key} contains disallowed characters")
    parts = path.split("/")
    if path.startswith("/") or any(p in ("", ".", "..") for p in parts) or not path.lower().endswith(".gguf"):
        raise ValueError(f"{key} must be a relative .gguf path inside ./models")
    return path


def derive_model_alias(model_repo: str) -> str:
    tail = (model_repo or "").strip().split("/")[-1].strip()
    if not tail:
        return "Local-Model"
    alias = re.sub(r"(?i)[-_]gguf$", "", tail).strip("-_ ")
    return alias or tail


def validate_quant_name(quant: Any) -> str:
    """Validate MODEL_QUANT strictly: non-empty, no control chars, whitespace, or path traversal."""
    if not isinstance(quant, str):
        raise ValueError("quant must be a string")
    if not quant:
        raise ValueError("quant cannot be empty")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in quant):
        raise ValueError("quant contains invalid control characters")
    if any(ch.isspace() for ch in quant):
        raise ValueError("quant cannot contain whitespace")
    if "/" in quant or "\\" in quant or ".." in quant or quant in (".", ".."):
        raise ValueError("quant cannot contain path separators or traversal sequences")
    if not _QUANT_NAME_RE.fullmatch(quant):
        raise ValueError("quant contains invalid characters (allowed: letters, digits, '.', '_', '-')")
    return quant


def _validate_updates(updates: dict[str, Any]) -> dict[str, str]:
    cleaned: dict[str, str] = {}
    for key, raw_val in updates.items():
        if key not in SAFE_SETTINGS_KEYS or raw_val is None:
            continue
        if key in _INT_SETTING_BOUNDS:
            lo, hi = _INT_SETTING_BOUNDS[key]
            try:
                num = int(raw_val)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{key} must be an integer") from exc
            if num < lo or num > hi:
                raise ValueError(f"{key} must be between {lo} and {hi}")
            cleaned[key] = str(num)
        elif key == "MODEL_QUANT":
            cleaned[key] = validate_quant_name(str(raw_val))
        elif key == "MODEL_REPO":
            cleaned[key] = validate_repo_name(str(raw_val))
        elif key == "LLAMA_EXTRA_ARGS":
            cleaned[key] = validate_extra_args(str(raw_val))
        elif key in ("MODEL_FILE", "MMPROJ_FILE"):
            cleaned[key] = validate_model_file(str(raw_val), key)
        else:
            val_str = str(raw_val).strip()
            if not val_str:
                raise ValueError(f"{key} cannot be empty")
            if any(ch in val_str for ch in ("\n", "\r", "\x00")):
                raise ValueError(f"{key} contains invalid control characters")
            cleaned[key] = val_str
    return cleaned


def _save_env(cleaned: dict[str, str]) -> None:
    if ENV_FILE.is_file():
        existing_lines = ENV_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
    elif ENV_EXAMPLE_FILE.is_file():
        existing_lines = ENV_EXAMPLE_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
    else:
        existing_lines = []

    updated_keys: set[str] = set()
    new_lines: list[str] = []
    key_pattern = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")

    for line in existing_lines:
        match = key_pattern.match(line)
        if match and match.group(1) in cleaned:
            key = match.group(1)
            new_lines.append(f"{key}={cleaned[key]}")
            updated_keys.add(key)
        else:
            new_lines.append(line)

    for key, val in cleaned.items():
        if key not in updated_keys:
            new_lines.append(f"{key}={val}")

    content = "\n".join(new_lines).rstrip("\n") + "\n"

    fd, tmp_path = tempfile.mkstemp(prefix=".env.tmp.", dir=str(PROJECT_ROOT))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp_path, ENV_FILE)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def write_env_settings(updates: dict[str, Any]) -> dict[str, Any]:
    cleaned = _validate_updates(updates)
    if cleaned:
        _save_env(cleaned)
    return read_env_settings()


def ensure_api_key() -> str:
    key = get_env("LLAMA_API_KEY")
    if not key and "LLAMA_API_KEY" not in os.environ:
        key = secrets.token_hex(24)
        _save_env({"LLAMA_API_KEY": key})
    return key


def resolve_models_dir(models_dir: Path | None = None) -> Path:
    """Resolve the local models cache directory (MODELS_DIR env or PROJECT_ROOT/models)."""
    if models_dir is not None:
        return Path(models_dir)
    env_dir = get_env("MODELS_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    return PROJECT_ROOT / "models"


def _bytes_to_gb(total_bytes: int) -> float:
    if total_bytes <= 0:
        return 0.0
    gb = total_bytes / (1024**3)
    if gb >= 0.05:
        return round(gb, 1)
    return round(gb, 4)


def _is_mmproj_filename(filename: str) -> bool:
    low = filename.lower()
    return low.startswith(("mmproj-", "mmproj_")) or low in ("mmproj.gguf", "mmproj.gguf.incomplete")


def _model_stem(filename: str) -> str:
    return _ANY_SHARD_SUFFIX_RE.sub("", re.sub(r"(\.gguf)?(\.incomplete)?$", "", filename, count=1, flags=re.IGNORECASE))


def _infer_quant_id_from_filename(filename: str, model_repo: str) -> str:
    stem = _model_stem(filename)

    repo_tail = model_repo.split("/")[-1].strip()
    repo_base = re.sub(r"-gguf$", "", repo_tail, flags=re.IGNORECASE)
    prefixes = sorted({p for p in (repo_tail, repo_base) if p}, key=len, reverse=True)
    stem_low = stem.lower()
    for prefix in prefixes:
        for sep in ("-", "_"):
            cand = prefix.lower() + sep
            if stem_low.startswith(cand) and len(stem) > len(cand):
                return stem[len(cand) :]

    for preset in get_curated_quants_for_repo(model_repo):
        pid = preset["id"]
        if stem == pid or stem.endswith(f"-{pid}") or stem.endswith(f"_{pid}"):
            return pid

    return stem


def _tree_entry_quant_id(path_str: str, model_repo: str) -> str:
    parts = [p for p in path_str.strip("/").split("/") if p]
    if not parts:
        return ""
    *folders, filename = parts
    inferred = _infer_quant_id_from_filename(filename, model_repo)
    if not folders:
        return inferred
    folder = folders[0]
    stem = _model_stem(filename).lower()
    quant = _QUANT_TAIL_RE.search(stem)
    if quant is None or re.search(rf"(?:^|[-_.]){re.escape(quant.group(1))}(?:$|[-_.])", folder.lower()):
        return folder
    return inferred if folder.lower() == "gguf" or folder.lower() in stem else f"{folder}-{inferred}"


def quant_files(snapshot: Path, model_repo: str) -> dict[str, list[Path]]:
    found: dict[str, list[Path]] = {}
    for path in sorted(snapshot.rglob("*")):
        inside = path.relative_to(snapshot)
        name = path.name.lower()
        if (path.is_dir() and not path.is_symlink()) or _is_mmproj_filename(name):
            continue
        if inside.parts[0].startswith(".") or not name.endswith((".gguf", ".gguf.incomplete")):
            continue
        qid = _tree_entry_quant_id(inside.as_posix(), model_repo)
        if qid:
            found.setdefault(qid, []).append(path)
    return found


def _inspect_quant_entries(entries: list[Path]) -> dict[str, Any]:
    total_bytes = 0
    gguf_files: list[str] = []
    shard_indices: set[int] = set()
    shard_totals: set[int] = set()
    has_incomplete = False
    has_broken_or_empty = False

    for entry in sorted(entries, key=lambda p: p.name):
        if entry.is_dir():
            continue
        fname = entry.name
        if _is_mmproj_filename(fname):
            continue
        fname_low = fname.lower()

        symlink_incomplete = False
        if entry.is_symlink():
            try:
                symlink_incomplete = os.readlink(entry).lower().endswith(".incomplete")
            except OSError:
                symlink_incomplete = False

        if fname_low.endswith(".incomplete") or symlink_incomplete:
            has_incomplete = True
            if entry.exists():
                try:
                    total_bytes += entry.stat().st_size
                except OSError:
                    pass
            continue

        if not fname_low.endswith(".gguf"):
            continue

        gguf_files.append(fname)
        if not entry.exists() or not entry.is_file():
            has_broken_or_empty = True
            continue

        try:
            fsize = entry.stat().st_size
        except OSError:
            fsize = 0

        if fsize <= 0:
            has_broken_or_empty = True
        total_bytes += fsize

        shard_match = _SHARD_RE.search(fname)
        if shard_match:
            shard_indices.add(int(shard_match.group(1)))
            shard_totals.add(int(shard_match.group(2)))

    downloaded = bool(gguf_files or has_incomplete or has_broken_or_empty)
    if not gguf_files or has_incomplete or has_broken_or_empty:
        complete = False
    elif shard_indices:
        if len(shard_totals) != 1:
            complete = False
        else:
            expected_total = next(iter(shard_totals))
            complete = expected_total >= 1 and shard_indices == set(range(1, expected_total + 1))
    else:
        complete = True

    return {
        "downloaded": downloaded,
        "complete": complete,
        "size_gb": _bytes_to_gb(total_bytes) if downloaded else 0.0,
        "files": gguf_files,
        "_total_bytes": total_bytes,
    }


def _repo_cache_dir(models_dir: Path, model_repo: str) -> Path:
    return models_dir / f"models--{model_repo.replace('/', '--')}"


def _discover_hf_cache_quants(models_dir: Path, model_repo: str) -> dict[str, dict[str, Any]]:
    if not model_repo or not models_dir.is_dir():
        return {}

    repo_cache_dir = _repo_cache_dir(models_dir, model_repo)
    snapshots_dir = repo_cache_dir / "snapshots"
    if not snapshots_dir.is_dir():
        return {}

    preferred_rev = ""
    refs_main = repo_cache_dir / "refs" / "main"
    if refs_main.is_file():
        try:
            preferred_rev = refs_main.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            preferred_rev = ""

    best_by_quant: dict[str, tuple[tuple[int, int, int, int], dict[str, Any]]] = {}

    for snap_dir in sorted(snapshots_dir.iterdir(), key=lambda p: p.name):
        if not snap_dir.is_dir() or snap_dir.name.startswith("."):
            continue

        try:
            grouped_entries = quant_files(snap_dir, model_repo)
        except OSError:
            continue

        is_pref = int(bool(preferred_rev and snap_dir.name == preferred_rev))
        for qid, entries in grouped_entries.items():
            info = _inspect_quant_entries(entries)
            if not info["downloaded"]:
                continue
            rank = (
                int(info["complete"]),
                is_pref,
                int(info["_total_bytes"]),
                len(info["files"]),
            )
            prev = best_by_quant.get(qid)
            if prev is None or rank > prev[0]:
                best_by_quant[qid] = (rank, info)

    return {qid: info for qid, (_rank, info) in best_by_quant.items()}


def list_model_quants(
    models_dir: Path | None = None,
    model_repo: str | None = None,
    active_quant: str | None = None,
) -> list[dict[str, Any]]:
    """Discover cached HF GGUF quants and merge with curated presets and active MODEL_QUANT."""
    cfg = get_runtime_config()
    resolved_repo = (model_repo if model_repo is not None else cfg["model_repo"]).strip()
    resolved_active = (active_quant if active_quant is not None else cfg["model_quant"]).strip()
    resolved_dir = resolve_models_dir(models_dir)

    curated = get_curated_quants_for_repo(resolved_repo)
    discovered = _discover_hf_cache_quants(resolved_dir, resolved_repo)
    items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for preset in curated:
        qid = preset["id"]
        seen_ids.add(qid)
        cached = discovered.get(qid)
        items.append(
            {
                "id": qid,
                "label": preset["label"],
                "note": preset["note"],
                "est_gb": preset["est_gb"],
                "downloaded": cached["downloaded"] if cached else False,
                "complete": cached["complete"] if cached else False,
                "size_gb": cached["size_gb"] if cached else 0.0,
                "files": list(cached["files"]) if cached else [],
                "active": qid == resolved_active,
            }
        )

    for qid in sorted(discovered):
        if qid in seen_ids:
            continue
        seen_ids.add(qid)
        cached = discovered[qid]
        items.append(
            {
                "id": qid,
                "label": qid,
                "note": "Local cache" if cached["complete"] else "Partial cache",
                "est_gb": None,
                "downloaded": cached["downloaded"],
                "complete": cached["complete"],
                "size_gb": cached["size_gb"],
                "files": list(cached["files"]),
                "active": qid == resolved_active,
            }
        )

    if resolved_active and resolved_active not in seen_ids:
        items.append(
            {
                "id": resolved_active,
                "label": resolved_active,
                "note": "Configured in .env",
                "est_gb": None,
                "downloaded": False,
                "complete": False,
                "size_gb": 0.0,
                "files": [],
                "active": True,
            }
        )

    return items


def _decode_hf_repo_dirname(dirname: str) -> str | None:
    if not dirname.startswith("models--"):
        return None
    rest = dirname[len("models--") :]
    if "--" not in rest:
        return None
    owner, repo_name = rest.split("--", 1)
    if not owner or not repo_name:
        return None
    candidate = f"{owner}/{repo_name}"
    try:
        return validate_repo_name(candidate)
    except ValueError:
        return None


def _discover_all_cached_repos(models_dir: Path) -> list[str]:
    if not models_dir.is_dir():
        return []
    repos: list[str] = []
    try:
        children = sorted(models_dir.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return []

    for entry in children:
        if not entry.is_dir():
            continue
        repo = _decode_hf_repo_dirname(entry.name)
        if not repo or not (entry / "snapshots").is_dir():
            continue
        if _discover_hf_cache_quants(models_dir, repo):
            repos.append(repo)
    return repos


def list_model_repos(
    models_dir: Path | None = None,
    active_repo: str | None = None,
    active_quant: str | None = None,
    active_alias: str | None = None,
) -> list[dict[str, Any]]:
    """List the active repo and all cached HF GGUF repositories with their quants."""
    cfg = get_runtime_config()
    resolved_dir = resolve_models_dir(models_dir)
    resolved_active_repo = (active_repo if active_repo is not None else cfg["model_repo"]).strip()
    resolved_active_quant = (active_quant if active_quant is not None else cfg["model_quant"]).strip()
    resolved_active_alias = (active_alias if active_alias is not None else cfg["model_alias"]).strip()

    discovered_repos = _discover_all_cached_repos(resolved_dir)
    ordered_repos: list[str] = []
    seen_lower: set[str] = set()

    if resolved_active_repo:
        ordered_repos.append(resolved_active_repo)
        seen_lower.add(resolved_active_repo.lower())

    for repo in discovered_repos:
        low = repo.lower()
        if low in seen_lower:
            continue
        seen_lower.add(low)
        ordered_repos.append(repo)

    result: list[dict[str, Any]] = []
    for repo in ordered_repos:
        is_active = bool(resolved_active_repo and repo.lower() == resolved_active_repo.lower())
        quants = list_model_quants(
            models_dir=resolved_dir,
            model_repo=repo,
            active_quant=resolved_active_quant if is_active else "",
        )
        downloaded_quants = [q for q in quants if q.get("downloaded")]
        total_size_gb = round(sum(float(q.get("size_gb") or 0.0) for q in downloaded_quants), 1)
        alias = (resolved_active_alias or derive_model_alias(repo)) if is_active else derive_model_alias(repo)
        result.append(
            {
                "repo": repo,
                "alias": alias,
                "active": is_active,
                "cached_count": len(downloaded_quants),
                "total_size_gb": total_size_gb,
                "quants": quants,
            }
        )
    return result


def get_models_catalog(models_dir: Path | None = None) -> dict[str, Any]:
    """Return active model repo, alias, active quant, cache path, and repo/quant catalog."""
    cfg = get_runtime_config()
    resolved_dir = resolve_models_dir(models_dir)
    repos = list_model_repos(
        models_dir=resolved_dir,
        active_repo=cfg["model_repo"],
        active_quant=cfg["model_quant"],
        active_alias=cfg["model_alias"],
    )
    active_quants = next((r["quants"] for r in repos if r["active"]), None)
    if active_quants is None:
        active_quants = list_model_quants(
            models_dir=resolved_dir,
            model_repo=cfg["model_repo"],
            active_quant=cfg["model_quant"],
        )
    return {
        "model_repo": cfg["model_repo"],
        "model_alias": cfg["model_alias"],
        "active_quant": cfg["model_quant"],
        "models_dir": str(resolved_dir),
        "quants": active_quants,
        "repos": repos,
    }


async def switch_model(
    quant: str,
    model_repo: str | None = None,
    model_alias: str | None = None,
    extra_args: str | None = None,
    model_file: str = "",
    mmproj_file: str = "",
) -> dict[str, Any]:
    """Persist MODEL_REPO/ALIAS/QUANT/FILE and the model's own LLAMA_EXTRA_ARGS to .env, then recreate llama-server."""
    cleaned_quant = validate_quant_name(quant)
    current_settings = read_env_settings()
    current_repo = str(current_settings.get("MODEL_REPO") or DEFAULTS["MODEL_REPO"]).strip()

    if model_repo is not None and str(model_repo).strip():
        target_repo = validate_repo_name(str(model_repo))
    else:
        target_repo = current_repo

    repo_changed = target_repo.lower() != current_repo.lower()
    updates: dict[str, Any] = {
        "MODEL_QUANT": cleaned_quant,
        "MODEL_FILE": validate_model_file(model_file),
        "MMPROJ_FILE": validate_model_file(mmproj_file, "MMPROJ_FILE"),
    }

    if repo_changed:
        updates["MODEL_REPO"] = target_repo
        if isinstance(model_alias, str) and model_alias.strip():
            updates["MODEL_ALIAS"] = model_alias.strip()
        else:
            updates["MODEL_ALIAS"] = derive_model_alias(target_repo)
    elif isinstance(model_alias, str) and model_alias.strip():
        updates["MODEL_ALIAS"] = model_alias.strip()

    if extra_args is not None:
        updates["LLAMA_EXTRA_ARGS"] = validate_extra_args(extra_args)

    saved = write_env_settings(updates)
    restart = await restart_llama()
    models = get_models_catalog()
    return {
        "ok": bool(restart.get("ok")),
        "model_repo": saved.get("MODEL_REPO", target_repo),
        "model_alias": saved.get("MODEL_ALIAS", derive_model_alias(target_repo)),
        "quant": cleaned_quant,
        "repo_changed": repo_changed,
        "settings": saved,
        "restart": restart,
        "models": models,
    }


async def last_start_error(tail: int = 80) -> str:
    rc, stdout, stderr = await _run_cmd("docker", "logs", "--tail", str(tail), CONTAINER_NAME, timeout=5.0)
    if rc != 0:
        return ""
    lines = (stdout + "\n" + stderr).splitlines()
    for line in reversed(lines):
        low = line.lower()
        if "error" in low or "invalid argument" in low or "unknown argument" in low:
            return line.strip()[:300]
    return ""


MODEL_MAX_CTX = 262144
MIN_CTX = 4096
_CTX_PRESETS: tuple[int, ...] = (16384, 32768, 65536, 131072)


def _resolve_quant_footprint_gb(
    quant: str,
    quants_list: list[dict[str, Any]],
    model_repo: str,
) -> float:
    for item in quants_list:
        if item.get("id") == quant:
            if item.get("complete") and float(item.get("size_gb") or 0.0) > 0:
                return float(item["size_gb"])
            if item.get("est_gb") is not None and float(item["est_gb"]) > 0:
                return float(item["est_gb"])
    for preset in get_curated_quants_for_repo(model_repo):
        if preset["id"] == quant:
            return float(preset["est_gb"])
    if model_repo.strip().lower() == "unsloth/qwen4-35b-a3b-gguf":
        return 29.0
    return 16.0


OS_RAM_MIB = 5120.0
KV_MIB_PER_1K = 26.0


def fit_context(
    est_gb: float,
    gpu: dict[str, Any],
    ram_total_bytes: float,
    fit_target_mib: int,
    *,
    model_max: int | None = None,
    bytes_per_token: float | None = None,
    taken: dict[str, float] | None = None,
) -> dict[str, Any]:
    model_max = model_max or MODEL_MAX_CTX
    taken = taken or {}
    gpu_base_mib = int(2400 + est_gb * 22)
    kv_mib_per_1k = bytes_per_token / 1024 if bytes_per_token else KV_MIB_PER_1K

    gpu_available = bool(gpu.get("available")) and float(gpu.get("vram_total_mib") or 0.0) > 0.0
    vram_total_mib_f = float(gpu["vram_total_mib"]) if gpu_available else None

    vram_max_ctx: int | None = None
    gpu_offload_credit_mib = 0.0
    if vram_total_mib_f is not None:
        headroom_mib = fit_target_mib * int(gpu.get("count") or 1)
        vram_usable_mib = max(0.0, vram_total_mib_f - taken.get("vram_mib", 0.0) - headroom_mib)
        vram_avail_for_ctx_mib = max(0.0, vram_usable_mib - gpu_base_mib)
        vram_max_ctx = int((vram_avail_for_ctx_mib / kv_mib_per_1k) * 1024)
        gpu_offload_credit_mib = min(vram_usable_mib, gpu_base_mib + 1500)

    ram_total_mib = ram_total_bytes / (1024**2)
    active_ram_mib = est_gb * 1024.0 * 0.62
    ram_avail_for_ctx_mib = max(
        0.0,
        ram_total_mib - max(OS_RAM_MIB, taken.get("ram_mib", 0.0)) - max(0.0, active_ram_mib - gpu_offload_credit_mib),
    )
    ram_max_ctx = int((ram_avail_for_ctx_mib / kv_mib_per_1k) * 1024)

    if vram_max_ctx is not None:
        raw_max = min(vram_max_ctx, ram_max_ctx, model_max)
        if min(vram_max_ctx, ram_max_ctx) >= model_max:
            limiting_factor = "model_ceiling"
        elif vram_max_ctx <= ram_max_ctx:
            limiting_factor = "vram"
        else:
            limiting_factor = "ram"
    else:
        raw_max = min(ram_max_ctx, model_max)
        limiting_factor = "model_ceiling" if ram_max_ctx >= model_max else "ram"

    step = 4096 if raw_max >= 8192 else 1024
    return {
        "raw_max": (raw_max // step) * step,
        "limiting_factor": limiting_factor,
        "gpu_name": str(gpu.get("name") or "NVIDIA GPU") if gpu_available else None,
        "vram_total_mib_f": vram_total_mib_f,
        "vram_total_mib": int(round(vram_total_mib_f)) if vram_total_mib_f is not None else None,
        "ram_total_gb": round(ram_total_bytes / (1024**3), 1),
    }


def quant_header(model_repo: str, quant: str) -> dict[str, Any]:
    snapshots = _repo_cache_dir(resolve_models_dir(), model_repo) / "snapshots"
    if not snapshots.is_dir():
        return {}
    for path in sorted(snapshots.rglob("*.gguf")):
        inside = path.relative_to(snapshots).as_posix().split("/", 1)[-1]
        if not _is_mmproj_filename(path.name) and _tree_entry_quant_id(inside, model_repo) == quant:
            meta = gguf_meta.read_metadata(path)
            if meta.get("general.architecture"):
                return meta
    return {}


async def estimate_max_context(
    quant: str | None = None,
    vram_fit_target_mib: int | None = None,
    model_repo: str | None = None,
) -> dict[str, Any]:
    """Estimate maximum safe CTX_SIZE from live GPU VRAM, host RAM, quant footprint, and headroom."""
    settings = read_env_settings()
    resolved_repo = (model_repo.strip() if isinstance(model_repo, str) else "") or str(
        settings.get("MODEL_REPO") or DEFAULTS["MODEL_REPO"]
    )
    resolved_quant = (quant.strip() if isinstance(quant, str) else "") or str(
        settings.get("MODEL_QUANT") or DEFAULTS["MODEL_QUANT"]
    )
    if vram_fit_target_mib is None:
        env_fit = settings.get("VRAM_FIT_TARGET_MIB")
        raw_fit = int(DEFAULTS["VRAM_FIT_TARGET_MIB"] if env_fit is None else env_fit)
    else:
        raw_fit = int(vram_fit_target_mib)
    fit_target_mib = max(0, min(_INT_SETTING_BOUNDS["VRAM_FIT_TARGET_MIB"][1], raw_fit))

    def _safe_quants() -> list[dict[str, Any]]:
        try:
            return list_model_quants(model_repo=resolved_repo, active_quant=resolved_quant)
        except OSError:
            return []

    gpu, quants_list, vm, taken, header = await asyncio.gather(
        system_monitor.get_gpu_telemetry(),
        asyncio.to_thread(_safe_quants),
        asyncio.to_thread(psutil.virtual_memory),
        asyncio.to_thread(system_monitor.memory_taken_by_others),
        asyncio.to_thread(quant_header, resolved_repo, resolved_quant),
    )
    longest, bytes_per_token = gguf_meta.context_limits(header)
    model_max = longest or MODEL_MAX_CTX

    est_gb = _resolve_quant_footprint_gb(resolved_quant, quants_list, resolved_repo)
    fit = fit_context(
        est_gb,
        gpu,
        float(vm.total),
        fit_target_mib,
        model_max=model_max,
        bytes_per_token=bytes_per_token,
        taken=taken,
    )
    gpu_name = fit["gpu_name"]
    vram_total_mib_f = fit["vram_total_mib_f"]
    vram_total_mib = fit["vram_total_mib"]
    ram_total_gb = fit["ram_total_gb"]
    limiting_factor = fit["limiting_factor"]
    max_fit_ctx = max(min(MIN_CTX, model_max), fit["raw_max"])

    presets = sorted({p for p in _CTX_PRESETS if p <= max_fit_ctx} | {max_fit_ctx})

    if limiting_factor == "vram":
        limit_label = "VRAM-limited"
    elif limiting_factor == "ram":
        limit_label = "RAM-limited"
    else:
        limit_label = "Model ceiling"

    if vram_total_mib_f is not None:
        vram_gb = vram_total_mib_f / 1024.0
        hw_part = f"{vram_gb:.1f} GB VRAM − {fit_target_mib} MiB headroom · {ram_total_gb:.1f} GB RAM"
    else:
        hw_part = f"No GPU detected · {ram_total_gb:.1f} GB RAM"

    summary = f"Max fit: {max_fit_ctx:,} tokens ({limit_label} · {hw_part} · {resolved_quant})"

    return {
        "max_fit_ctx": max_fit_ctx,
        "model_max_ctx": model_max,
        "limiting_factor": limiting_factor,
        "gpu_name": gpu_name,
        "vram_total_mib": vram_total_mib,
        "vram_fit_target_mib": fit_target_mib,
        "ram_total_gb": ram_total_gb,
        "model_repo": resolved_repo,
        "quant": resolved_quant,
        "quant_est_gb": round(est_gb, 2),
        "presets": presets,
        "summary": summary,
    }


_HF_TREE_CACHE_TTL_S = 600.0
_HF_TREE_FAIL_TTL_S = 60.0
_hf_tree_cache: dict[str, tuple[float, list[dict[str, Any]] | None]] = {}

_DOWNLOAD_STALLED_S = 60.0
_DOWNLOAD_SPEED_WINDOW_S = 15.0
_download_speed_key: tuple[str, str] | None = None
_download_speed_samples: deque[tuple[float, int]] = deque(maxlen=64)


def _format_gb(num_bytes: int) -> str:
    if num_bytes <= 0:
        return "0.0 GB"
    gb = num_bytes / (1024**3)
    if gb >= 1.0:
        return f"{gb:.1f} GB"
    mb = num_bytes / (1024**2)
    return f"{mb:.0f} MB"


def _format_speed(bps: float) -> str:
    if bps <= 0:
        return ""
    mbps = bps / (1024**2)
    if mbps >= 1.0:
        return f"{mbps:.1f} MB/s"
    kbps = bps / 1024.0
    return f"{kbps:.0f} KB/s"


def _format_eta(seconds: int | None) -> str:
    if seconds is None or seconds < 0:
        return ""
    if seconds < 60:
        return f"{seconds}s"
    mins, rem_s = divmod(seconds, 60)
    if mins < 60:
        return f"{mins}m {rem_s:02d}s"
    hours, rem_m = divmod(mins, 60)
    return f"{hours}h {rem_m:02d}m"


async def _fetch_hf_repo_tree(model_repo: str) -> list[dict[str, Any]] | None:
    """Fetch recursive file tree from Hugging Face Hub with an in-memory TTL cache."""
    repo_key = (model_repo or "").strip()
    if not repo_key or "/" not in repo_key:
        return None

    now = time.monotonic()
    cached = _hf_tree_cache.get(repo_key)
    if cached is not None:
        ts, data = cached
        ttl = _HF_TREE_CACHE_TTL_S if data is not None else _HF_TREE_FAIL_TTL_S
        if now - ts < ttl:
            return data

    url = f"https://huggingface.co/api/models/{repo_key}/tree/main"
    headers: dict[str, str] = {"Accept": "application/json"}
    hf_token = get_env("HF_TOKEN", "").strip()
    if hf_token:
        headers["Authorization"] = f"Bearer {hf_token}"

    try:
        async with httpx.AsyncClient(timeout=5.0, follow_redirects=True) as client:
            resp = await client.get(url, params={"recursive": "true"}, headers=headers)
            if resp.status_code != 200:
                _hf_tree_cache[repo_key] = (now, None)
                return None
            payload = resp.json()
            if not isinstance(payload, list):
                _hf_tree_cache[repo_key] = (now, None)
                return None
            entries = [item for item in payload if isinstance(item, dict) and item.get("type") == "file"]
            _hf_tree_cache[repo_key] = (now, entries)
            return entries
    except Exception:
        _hf_tree_cache[repo_key] = (now, None)
        return None


def _scan_active_download_blobs(repo_cache_dir: Path, skip_oids: Collection[str] = ()) -> list[dict[str, Any]]:
    blobs_dir = repo_cache_dir / "blobs"
    if not blobs_dir.is_dir():
        return []

    found: list[dict[str, Any]] = []
    try:
        entries = list(blobs_dir.iterdir())
    except OSError:
        return []

    for entry in entries:
        name = entry.name
        oid: str | None = None
        if name.endswith(".downloadInProgress"):
            oid = name[: -len(".downloadInProgress")]
        elif name.endswith(".incomplete"):
            oid = name[: -len(".incomplete")]
        if not oid or oid in skip_oids:
            continue
        try:
            st = entry.stat()
        except OSError:
            continue
        if time.time() - st.st_mtime > _DOWNLOAD_STALLED_S:
            continue
        found.append(
            {
                "oid": oid,
                "path": entry,
                "size_bytes": int(st.st_size),
                "mtime": float(st.st_mtime),
            }
        )

    found.sort(key=lambda item: item["mtime"], reverse=True)
    return found


def _update_download_speed(key: tuple[str, str], downloaded_bytes: int, now: float | None = None) -> float:
    global _download_speed_key
    ts = time.monotonic() if now is None else now
    if _download_speed_key != key:
        _download_speed_key = key
        _download_speed_samples.clear()
    elif _download_speed_samples and downloaded_bytes < _download_speed_samples[-1][1]:
        _download_speed_samples.clear()

    if not _download_speed_samples or ts - _download_speed_samples[-1][0] >= 0.4:
        _download_speed_samples.append((ts, downloaded_bytes))

    while len(_download_speed_samples) > 2 and ts - _download_speed_samples[0][0] > _DOWNLOAD_SPEED_WINDOW_S:
        _download_speed_samples.popleft()

    if len(_download_speed_samples) < 2:
        return 0.0
    oldest_ts, oldest_bytes = _download_speed_samples[0]
    newest_ts, newest_bytes = _download_speed_samples[-1]
    dt = newest_ts - oldest_ts
    delta = newest_bytes - oldest_bytes
    if dt < 0.4 or delta <= 0:
        return 0.0
    return delta / dt


async def get_download_progress(
    models_dir: Path | None = None,
    model_repo: str | None = None,
    active_quant: str | None = None,
    models_catalog: dict[str, Any] | None = None,
    skip_oids: Collection[str] = (),
) -> dict[str, Any]:
    """Inspect HF cache blobs/*.downloadInProgress + HF repo metadata for live download progress."""
    cfg = get_runtime_config()
    resolved_repo = (model_repo if model_repo is not None else cfg["model_repo"]).strip()
    resolved_quant = (active_quant if active_quant is not None else cfg["model_quant"]).strip()
    resolved_dir = resolve_models_dir(models_dir)

    inactive: dict[str, Any] = {
        "active": False,
        "model_repo": resolved_repo,
        "quant": resolved_quant,
        "downloaded_bytes": 0,
        "total_bytes": 0,
        "total_estimated": False,
        "percent": 0.0,
        "speed_bps": 0.0,
        "eta_seconds": None,
        "current_file": None,
        "active_oid": None,
        "shards_completed": 0,
        "shards_total": 0,
        "summary": "",
    }
    if not resolved_repo:
        return inactive

    repo_cache_dir = _repo_cache_dir(resolved_dir, resolved_repo)
    active_blobs = await asyncio.to_thread(_scan_active_download_blobs, repo_cache_dir, skip_oids)
    if not active_blobs:
        return inactive

    primary_blob = active_blobs[0]
    active_oid = str(primary_blob["oid"])
    blobs_dir = repo_cache_dir / "blobs"

    tree = await _fetch_hf_repo_tree(resolved_repo)

    downloaded_bytes = 0
    total_bytes = 0
    total_estimated = False
    current_file: str | None = None
    shards_completed = 0
    shards_total = 0

    if tree:
        records: list[tuple[dict[str, Any], str]] = []
        for item in tree:
            path_str = str(item.get("path") or "")
            fname = path_str.rsplit("/", 1)[-1]
            if not fname.lower().endswith(".gguf") or _is_mmproj_filename(fname):
                continue
            lfs = item.get("lfs") if isinstance(item.get("lfs"), dict) else {}
            rec = {
                "path": path_str,
                "filename": fname,
                "oid": str(lfs.get("oid") or "").strip(),
                "size": int(lfs.get("size") or item.get("size") or 0),
            }
            records.append((rec, _tree_entry_quant_id(path_str, resolved_repo).lower()))
        oid_map = {rec["oid"]: rec for rec, _ in records if rec["oid"]}
        quant_low = resolved_quant.lower()
        quant_entries = [rec for rec, qid in records if quant_low and qid == quant_low]

        matched_active = oid_map.get(active_oid)
        if matched_active:
            current_file = matched_active["filename"]
            # If the actively downloading blob belongs to a different quant than active_quant,
            # or if active_quant didn't match tree entries, group by the matched file's quant.
            if not quant_entries or not any(e["oid"] == active_oid for e in quant_entries):
                inferred_q = _tree_entry_quant_id(matched_active["path"], resolved_repo)
                if inferred_q:
                    quant_entries = [rec for rec, qid in records if qid == inferred_q.lower()]

        if quant_entries:
            shards_total = len(quant_entries)
            active_by_oid = {b["oid"]: b["size_bytes"] for b in active_blobs}
            for rec in quant_entries:
                rec_oid = rec["oid"]
                rec_size = rec["size"]
                total_bytes += rec_size
                if rec_oid and (blobs_dir / rec_oid).is_file():
                    try:
                        downloaded_bytes += (blobs_dir / rec_oid).stat().st_size
                    except OSError:
                        downloaded_bytes += rec_size
                    shards_completed += 1
                elif rec_oid and rec_oid in active_by_oid:
                    downloaded_bytes += active_by_oid[rec_oid]
        elif matched_active:
            shards_total = 1
            total_bytes = matched_active["size"]
            downloaded_bytes = int(primary_blob["size_bytes"])

    if total_bytes <= 0:
        # Fallback when HF API is offline or blob isn't in tree: use active blobs + estimated quant footprint
        downloaded_bytes = sum(int(b["size_bytes"]) for b in active_blobs)
        quants_list = (
            list(models_catalog.get("quants") or [])
            if isinstance(models_catalog, dict)
            else list_model_quants(models_dir=resolved_dir, model_repo=resolved_repo, active_quant=resolved_quant)
        )
        # Include any already-completed shards in snapshots for this quant
        for q in quants_list:
            if q.get("id") == resolved_quant and q.get("downloaded") and not q.get("complete"):
                downloaded_bytes += int(float(q.get("size_gb") or 0.0) * (1024**3))
                break
        est_gb = _resolve_quant_footprint_gb(resolved_quant, quants_list, resolved_repo)
        total_bytes = max(downloaded_bytes, int(est_gb * (1024**3)))
        total_estimated = True

    percent = round(min(100.0, (downloaded_bytes / total_bytes) * 100.0), 1) if total_bytes > 0 else 0.0
    speed_bps = _update_download_speed((resolved_repo, resolved_quant), downloaded_bytes)
    eta_seconds: int | None = None
    if speed_bps > 0 and total_bytes > downloaded_bytes:
        eta_seconds = int((total_bytes - downloaded_bytes) / speed_bps)

    shard_str = ""
    if shards_total > 1:
        active_shard_num = min(shards_total, shards_completed + 1)
        shard_str = f" (shard {active_shard_num}/{shards_total})"

    approx_prefix = "~" if total_estimated else ""
    parts = [
        f"Downloading {resolved_quant}{shard_str}: "
        f"{_format_gb(downloaded_bytes)} / {approx_prefix}{_format_gb(total_bytes)} ({percent:.1f}%)"
    ]
    speed_str = _format_speed(speed_bps)
    if speed_str:
        parts.append(speed_str)
    eta_str = _format_eta(eta_seconds)
    if eta_str:
        parts.append(f"ETA {eta_str}")
    summary = " · ".join(parts)

    return {
        "active": True,
        "model_repo": resolved_repo,
        "quant": resolved_quant,
        "downloaded_bytes": downloaded_bytes,
        "total_bytes": total_bytes,
        "total_estimated": total_estimated,
        "percent": percent,
        "speed_bps": round(speed_bps, 1),
        "eta_seconds": eta_seconds,
        "current_file": current_file,
        "active_oid": active_oid,
        "shards_completed": shards_completed,
        "shards_total": shards_total,
        "summary": summary,
    }
