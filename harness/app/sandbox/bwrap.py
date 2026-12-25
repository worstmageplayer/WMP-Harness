import functools
import os
import platform
import re
import resource
import shutil
import subprocess
from pathlib import Path
from typing import Any

import psutil

from .common import SandboxUnavailableError

GIB = 1024**3
MAX_PROCESSES = 512
MAX_TMP_BYTES = GIB


def rootfs_mount_args() -> list[str]:
    args: list[str] = []
    if Path("/usr").is_dir():
        args.extend(["--ro-bind", "/usr", "/usr"])

    for path in ("/bin", "/sbin", "/lib", "/lib64"):
        if os.path.islink(path):
            args.extend(["--symlink", os.readlink(path).lstrip("/"), path])
        elif os.path.isdir(path):
            args.extend(["--ro-bind", path, path])

    for path in ("/etc/ld.so.cache", "/etc/alternatives", "/etc/ssl/certs", "/etc/ca-certificates", "/etc/localtime"):
        if os.path.exists(path):
            args.extend(["--ro-bind", path, path])
    return args


def require_bwrap() -> str:
    binary = shutil.which("bwrap")
    if not binary:
        raise SandboxUnavailableError(
            "Kernel sandbox (bwrap) is not installed or not in PATH. Refusing unsandboxed execution."
        )
    return binary


def bwrap_command(
    argv: list[str],
    *,
    mounts: list[str] | None = None,
    env: dict[str, str] | None = None,
    cwd: Path | None = None,
) -> list[str]:
    return [
        require_bwrap(),
        "--unshare-all",
        "--new-session",
        "--die-with-parent",
        "--clearenv",
        *rootfs_mount_args(),
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        *_tmp_size_args(),
        "--tmpfs",
        "/tmp",
        *(mounts or []),
        *(part for key, value in (env or {}).items() for part in ("--setenv", key, value)),
        *(["--chdir", str(cwd)] if cwd else []),
        "--",
        *argv,
    ]


def refuse_if_not_started(returncode: int, stderr: str) -> None:
    if returncode != 0 and any(line.lstrip().startswith("bwrap:") for line in stderr.splitlines()):
        raise SandboxUnavailableError(
            f"Kernel sandbox (bwrap) failed to initialize: {stderr.strip()}. Refusing unsandboxed execution."
        )


def _memory_bytes() -> int:
    return max(2 * GIB, min(8 * GIB, psutil.virtual_memory().total // 4))


def _counts_processes_per_sandbox() -> bool:
    found = re.match(r"(\d+)\.(\d+)", platform.release())
    return found is not None and (int(found[1]), int(found[2])) >= (5, 14)


def with_limits(argv: list[str], cpu_seconds: int | None = None, file_bytes: int | None = None) -> list[str]:
    prlimit = shutil.which("prlimit")
    if not prlimit:
        return argv

    def cap(limit: int, wanted: int) -> int:
        hard = resource.getrlimit(limit)[1]
        return wanted if hard == resource.RLIM_INFINITY else min(hard, wanted)

    options = [f"--data={cap(resource.RLIMIT_DATA, _memory_bytes())}", "--core=0"]
    if _counts_processes_per_sandbox():
        options.append(f"--nproc={cap(resource.RLIMIT_NPROC, MAX_PROCESSES)}")
    if cpu_seconds is not None:
        options.append(f"--cpu={max(1, cap(resource.RLIMIT_CPU, cpu_seconds))}")
    if file_bytes is not None:
        options.append(f"--fsize={max(1024 * 1024, cap(resource.RLIMIT_FSIZE, file_bytes))}")
    return [prlimit, *options, "--", *argv]


def _session_env() -> dict[str, str]:
    return {key: os.environ[key] for key in ("PATH", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS") if key in os.environ}


def _scope_command(argv: list[str]) -> list[str]:
    limits = (f"MemoryMax={_memory_bytes()}", "MemorySwapMax=0", f"TasksMax={MAX_PROCESSES}")
    return ["systemd-run", "--user", "--scope", "--quiet", "--collect", *(f"--property={limit}" for limit in limits), "--", *argv]


@functools.cache
def _has_scopes() -> bool:
    if not shutil.which("systemd-run"):
        return False
    try:
        res = subprocess.run(_scope_command(["true"]), capture_output=True, timeout=5.0, env=_session_env(), check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return res.returncode == 0 and not res.stderr


def in_scope(argv: list[str]) -> tuple[list[str], dict[str, str]]:
    return (_scope_command(argv), _session_env()) if _has_scopes() else (argv, {})


@functools.cache
def _tmp_size_args() -> tuple[str, ...]:
    res = subprocess.run([require_bwrap(), "--help"], capture_output=True, text=True, timeout=5.0, check=False)
    return ("--size", str(MAX_TMP_BYTES)) if "--size " in res.stdout + res.stderr else ()


def _userns_clone() -> int | None:
    try:
        return int(Path("/proc/sys/kernel/unprivileged_userns_clone").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def _version(binary: str) -> str | None:
    res = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=2.0, check=False)
    text = (res.stdout or res.stderr).strip()
    return text.replace("bubblewrap", "").strip() if text else None


def _probe_failure() -> str | None:
    true_bin = "/bin/true" if Path("/bin/true").exists() else "/usr/bin/true"
    try:
        res = subprocess.run(
            bwrap_command([true_bin]), capture_output=True, text=True, timeout=3.0, env={}, check=False
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return f"bwrap namespace probe failed: {exc}"
    if res.returncode == 0:
        return None
    return (res.stderr or res.stdout or "bwrap namespace probe failed").strip()


def detect_bwrap() -> dict[str, Any]:
    binary = shutil.which("bwrap")
    info = {"available": False, "binary": binary, "version": None, "userns_clone": _userns_clone(), "reason": None}
    if not binary:
        return {**info, "reason": "bubblewrap (bwrap) binary not found in PATH."}
    try:
        info["version"] = _version(binary)
    except (OSError, subprocess.SubprocessError) as exc:
        return {**info, "reason": f"Failed to run bwrap --version: {exc}"}
    failure = _probe_failure()
    return {**info, "available": failure is None, "reason": failure}
