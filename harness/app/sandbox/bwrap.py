import os
import resource
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .common import SandboxUnavailableError


def rootfs_mount_args() -> list[str]:
    args: list[str] = []
    if Path("/usr").is_dir():
        args.extend(["--ro-bind", "/usr", "/usr"])

    for path in ("/bin", "/sbin", "/lib", "/lib64"):
        if os.path.islink(path):
            args.extend(["--symlink", os.readlink(path).lstrip("/"), path])
        elif os.path.isdir(path):
            args.extend(["--ro-bind", path, path])

    for path in ("/etc/ld.so.cache", "/etc/ssl/certs", "/etc/ca-certificates", "/etc/localtime"):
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


def with_limits(argv: list[str], cpu_seconds: int, file_bytes: int) -> list[str]:
    prlimit = shutil.which("prlimit")
    if not prlimit:
        return argv

    def cap(limit: int, wanted: int) -> int:
        hard = resource.getrlimit(limit)[1]
        return wanted if hard == resource.RLIM_INFINITY else min(hard, wanted)

    cpu = max(1, cap(resource.RLIMIT_CPU, cpu_seconds))
    size = max(1024 * 1024, cap(resource.RLIMIT_FSIZE, file_bytes))
    return [prlimit, f"--cpu={cpu}", f"--fsize={size}", "--", *argv]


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
    except Exception as exc:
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
    except Exception as exc:
        return {**info, "reason": f"Failed to run bwrap --version: {exc}"}
    failure = _probe_failure()
    return {**info, "available": failure is None, "reason": failure}
