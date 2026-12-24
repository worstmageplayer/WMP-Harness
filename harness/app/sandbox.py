import asyncio
import fnmatch
import hashlib
import json
import os
import re
import resource
import shlex
import shutil
import subprocess
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import config as _cfg
from .text_edit import replace_in_file

SECRET_FILE_PATTERNS: tuple[str, ...] = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "id_rsa",
    "id_rsa.*",
    "id_ed25519",
    "id_ed25519.*",
    ".netrc",
    ".git-credentials",
    "*secret*",
    "*credentials*",
    "*.kdbx",
)

HARMLESS_ENV_BASENAMES: frozenset[str] = frozenset(
    {".env.example", ".env.sample", ".env.template"}
)

HARD_BLOCKED_SYSTEM_ROOTS: tuple[str, ...] = (
    "/",
    "/etc",
    "/root",
    "/var",
    "/proc",
    "/sys",
    "/dev",
    "/boot",
    "/usr",
    "/bin",
    "/sbin",
    "/lib",
    "/lib64",
    "/opt",
    "/run",
)

SENSITIVE_HOME_REL_DIRS: tuple[str, ...] = (
    ".ssh",
    ".gnupg",
    ".aws",
    ".kube",
    ".password-store",
    ".local/share/keyrings",
    ".config/gh",
    ".mozilla",
    ".config/chromium",
    ".config/google-chrome",
    ".config/BraveSoftware",
    ".docker",
)

HIGH_RISK_HOME_REL_DIRS: tuple[str, ...] = (
    "Documents",
    "Downloads",
    "Desktop",
    ".config",
    ".local",
    "Pictures",
    "Videos",
)

SENSITIVE_CHILD_NAMES: frozenset[str] = frozenset(
    {".ssh", ".gnupg", ".aws", ".kube", ".password-store", ".docker", ".mozilla"}
)

SKIP_WALK_DIRS: frozenset[str] = frozenset(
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

DEFAULT_POLICY: dict[str, Any] = {
    "allowed_dirs": [],
    "max_workbench_mb": 2048,
    "prune_days": 3,
}

_GIT_CREDENTIAL_URL_RE = re.compile(
    r"https?://[^/\s:@]+(?::[^/\s@]*)?@|^\s*(?:password|token)\s*=",
    re.IGNORECASE | re.MULTILINE,
)

_SAFE_GIT_FLAGS: tuple[str, ...] = (
    "-c",
    "core.fsmonitor=false",
    "-c",
    f"core.hooksPath={os.devnull}",
    "-c",
    "safe.bareRepository=explicit",
)
_COMMIT_ID_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_OWN_FILES_SCRIPT = (
    "find . -type f -links +1 -exec sh -c "
    "'for f; do cp -p \"$f\" \"$f.wmp-own\" && mv -f \"$f.wmp-own\" \"$f\" || exit 1; done' sh {} +"
)
_own_files_lock = threading.Lock()

_MAX_SECRET_OVERLAYS = 500
_MAX_SHELL_STDOUT = 16000
_MAX_SHELL_STDERR = 6000
_MAX_DIFF_CHARS = 200_000


class SandboxError(Exception):
    """Base error for Proposal Sandbox operations."""


class SandboxUnavailableError(RuntimeError):
    """Raised when kernel sandboxing (bwrap) is missing or fails to start (fail-closed)."""


class SandboxCommandError(PermissionError):
    """Raised when a shell command violates sandbox command policy."""


class SandboxPolicyError(PermissionError):
    """Raised when a path violates whitelist, secret-masking, or write boundaries."""


def _data_dir() -> Path:
    return Path(_cfg.DATA_DIR)


def _workspace_dir() -> Path:
    return Path(_cfg.WORKSPACE_DIR)


def _workbench_dir() -> Path:
    return Path(_cfg.WORKBENCH_DIR)


def _policy_path() -> Path:
    return Path(_cfg.SANDBOX_POLICY_PATH)


def _project_root() -> Path:
    return Path(_cfg.PROJECT_ROOT)


def _meta_dir() -> Path:
    return _workbench_dir() / ".meta"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_within(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _atomic_write_json(path: Path, data: Any) -> None:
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


def load_policy() -> dict[str, Any]:
    policy_file = _policy_path()
    policy = {**DEFAULT_POLICY, "allowed_dirs": []}
    if not policy_file.is_file():
        return policy
    try:
        raw = json.loads(policy_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return policy
    if not isinstance(raw, dict):
        return policy

    seen: set[str] = set()
    cleaned_dirs: list[str] = []
    for entry in raw.get("allowed_dirs") or []:
        raw_path = entry.get("path") if isinstance(entry, dict) else entry
        if not isinstance(raw_path, str) or not raw_path.strip():
            continue
        resolved_str = str(Path(raw_path).expanduser().resolve(strict=False))
        if resolved_str not in seen:
            seen.add(resolved_str)
            cleaned_dirs.append(resolved_str)

    policy["allowed_dirs"] = cleaned_dirs
    try:
        policy["max_workbench_mb"] = max(64, int(raw.get("max_workbench_mb", DEFAULT_POLICY["max_workbench_mb"])))
    except (TypeError, ValueError):
        pass
    try:
        policy["prune_days"] = max(1, int(raw.get("prune_days", DEFAULT_POLICY["prune_days"])))
    except (TypeError, ValueError):
        pass
    return policy


def save_policy(policy: dict[str, Any]) -> dict[str, Any]:
    normalized = {
        "allowed_dirs": list(dict.fromkeys(str(p) for p in (policy.get("allowed_dirs") or []))),
        "max_workbench_mb": max(64, int(policy.get("max_workbench_mb", DEFAULT_POLICY["max_workbench_mb"]))),
        "prune_days": max(1, int(policy.get("prune_days", DEFAULT_POLICY["prune_days"]))),
    }
    _atomic_write_json(_policy_path(), normalized)
    return normalized


def _hard_blocked_dirs() -> list[tuple[Path, str]]:
    home = Path.home().expanduser().resolve(strict=False)
    items: list[tuple[Path, str]] = []

    for sys_root in HARD_BLOCKED_SYSTEM_ROOTS:
        raw_p = Path(sys_root)
        items.append((raw_p, f"System root '{sys_root}' is hard-blocked."))
        res_p = raw_p.resolve(strict=False)
        if res_p != raw_p:
            items.append((res_p, f"System path '{sys_root}' ({res_p}) is hard-blocked."))

    for rel in SENSITIVE_HOME_REL_DIRS:
        p = (home / rel).resolve(strict=False)
        items.append((p, f"Sensitive user directory '~/{rel}' is hard-blocked."))

    data_resolved = _data_dir().resolve(strict=False)
    items.append((data_resolved, "Harness data directory is hard-blocked."))
    wb_resolved = _workbench_dir().resolve(strict=False)
    if not _is_within(wb_resolved, data_resolved):
        items.append((wb_resolved, "Harness workbench directory is hard-blocked."))
    ws_resolved = _workspace_dir().resolve(strict=False)
    if not _is_within(ws_resolved, data_resolved):
        items.append((ws_resolved, "Harness workspace directory is hard-blocked."))

    proj_root = _project_root().resolve(strict=False)
    items.append((proj_root / ".git", "Harness '.git' directory is hard-blocked."))
    items.append((proj_root / ".env", "Harness '.env' secrets file/path is hard-blocked."))
    return items


def _is_hard_blocked(resolved: Path) -> list[str]:
    reasons: list[str] = []
    for blocked_path, reason in _hard_blocked_dirs():
        if blocked_path == Path("/"):
            if resolved == Path("/"):
                reasons.append(reason)
        elif _is_within(resolved, blocked_path):
            reasons.append(reason)
    return list(dict.fromkeys(reasons))


def classify_directory(path_str: str) -> dict[str, Any]:
    """Classify a candidate whitelist directory into blocked, warn, or safe."""
    raw = str(path_str or "").strip()
    if not raw:
        raise ValueError("Directory path cannot be empty.")

    resolved = Path(raw).expanduser().resolve(strict=False)
    home = Path.home().expanduser().resolve(strict=False)
    proj_root = _project_root().resolve(strict=False)
    exists = resolved.is_dir()

    blocked_reasons = _is_hard_blocked(resolved)
    if blocked_reasons:
        return {
            "path": str(resolved),
            "allowed": False,
            "risk": "blocked",
            "reasons": blocked_reasons,
            "exists": exists,
        }

    warn_reasons: list[str] = []

    if resolved == home:
        warn_reasons.append(
            "Whitelisting your entire home directory exposes broad personal files (though sensitive dirs like ~/.ssh and ~/.gnupg remain blocked)."
        )
    elif home.parent != Path("/") and resolved == home.parent:
        warn_reasons.append(
            "Whitelisting /home encompasses user home directories across the machine."
        )

    for rel in HIGH_RISK_HOME_REL_DIRS:
        target = (home / rel).resolve(strict=False)
        if rel in (".config", ".local"):
            if _is_within(resolved, target):
                warn_reasons.append(
                    f"Directory '~/{rel}' frequently stores application tokens and local state."
                )
        elif resolved == target:
            warn_reasons.append(
                f"Directory '~/{rel}' is a broad personal folder that may contain private files."
            )

    if _is_within(resolved, proj_root):
        warn_reasons.append(
            "Directory is inside the WMP Harness repository (.env and data/ remain masked, and it contains harness code/scripts)."
        )

    if exists:
        found_sensitive: list[str] = []
        try:
            for child in resolved.iterdir():
                if child.name in SENSITIVE_CHILD_NAMES:
                    found_sensitive.append(child.name)
        except OSError:
            pass
        if found_sensitive:
            joined = ", ".join(sorted(found_sensitive))
            warn_reasons.append(
                f"Directory directly contains sensitive subdirectories ({joined}) which will remain masked."
            )

    if warn_reasons:
        return {
            "path": str(resolved),
            "allowed": True,
            "risk": "warn",
            "reasons": list(dict.fromkeys(warn_reasons)),
            "exists": exists,
        }

    return {
        "path": str(resolved),
        "allowed": True,
        "risk": "safe",
        "reasons": ["Specific project directory with no high-risk indicators."],
        "exists": exists,
    }


def add_allowed_dir(path_str: str, confirm_risky: bool = False) -> dict[str, Any]:
    info = classify_directory(path_str)
    if info["risk"] == "blocked":
        return {"ok": False, "status_code": 403, **info}
    if not info["exists"]:
        return {
            "ok": False,
            "status_code": 400,
            "reasons": ["Directory does not exist or is not a directory."],
            **{k: v for k, v in info.items() if k != "reasons"},
        }
    if info["risk"] == "warn" and not confirm_risky:
        return {"ok": False, "status_code": 409, "requires_confirm": True, **info}

    policy = load_policy()
    if info["path"] not in policy["allowed_dirs"]:
        policy["allowed_dirs"].append(info["path"])
        save_policy(policy)
    return {"ok": True, "status_code": 200, "classification": info, "status": get_sandbox_status()}


def remove_allowed_dir(path_str: str) -> bool:
    """Remove a directory from the whitelist. Returns True if removed."""
    raw = str(path_str or "").strip()
    if not raw:
        return False
    resolved_str = str(Path(raw).expanduser().resolve(strict=False))
    policy = load_policy()
    before = len(policy["allowed_dirs"])
    policy["allowed_dirs"] = [
        d for d in policy["allowed_dirs"] if d != resolved_str and d != raw
    ]
    if len(policy["allowed_dirs"]) == before:
        return False
    save_policy(policy)
    return True


def _matches_secret_basename(name: str) -> bool:
    lowered = name.lower()
    if lowered in HARMLESS_ENV_BASENAMES:
        return False
    for pattern in SECRET_FILE_PATTERNS:
        if fnmatch.fnmatch(lowered, pattern.lower()):
            return True
    return False


def _git_config_has_credentials(path: Path) -> bool:
    if path.name.lower() != "config" or ".git" not in path.parts:
        return False
    try:
        if not path.is_file():
            return False
        text = path.read_text(encoding="utf-8", errors="replace")[:65536]
    except OSError:
        return False
    return bool(_GIT_CREDENTIAL_URL_RE.search(text))


def is_secret_path(path: Path, root: Path | None = None) -> bool:
    """Return True if path matches secret filenames, sensitive dirs, or token-bearing .git/config."""
    parts = path.parts
    for seg in parts[:-1]:
        if seg in SENSITIVE_CHILD_NAMES:
            return True

    if _matches_secret_basename(path.name):
        return True

    if root is not None:
        try:
            rel_parts = path.relative_to(root).parts
        except ValueError:
            rel_parts = parts
        parent_parts = rel_parts[:-1]
    else:
        parent_parts = parts[:-1]

    for seg in parent_parts:
        seg_l = seg.lower()
        if seg_l in (".env", ".git-credentials") or fnmatch.fnmatch(seg_l, "*secret*") or fnmatch.fnmatch(seg_l, "*credentials*"):
            return True

    if _git_config_has_credentials(path):
        return True

    return False


def _allowed_dir_roots(policy: dict[str, Any] | None = None) -> list[Path]:
    pol = policy or load_policy()
    return [Path(d).expanduser().resolve(strict=False) for d in pol.get("allowed_dirs", [])]


def validate_read_path(path_str: str) -> Path:
    """Validate a path for read access (whitelisted dirs or workbench, blocking secrets & escapes)."""
    raw = str(path_str or "").strip()
    if not raw:
        raise SandboxPolicyError("Read path cannot be empty.")

    wb_root = _workbench_dir().resolve(strict=False)
    allowed_roots = _allowed_dir_roots()
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = wb_root / candidate

    # Check basename & sensitive path components before symlink resolution
    if _matches_secret_basename(candidate.name) or any(seg in SENSITIVE_CHILD_NAMES for seg in candidate.parts[:-1]):
        raise SandboxPolicyError(f"Access denied: '{path_str}' matches a protected secret pattern.")

    # Check relative secret directories if candidate syntactically sits under workbench or an allowed root
    if _is_within(candidate, wb_root) and is_secret_path(candidate, root=wb_root):
        raise SandboxPolicyError(f"Access denied: '{path_str}' matches a protected secret pattern.")
    for allowed_root in allowed_roots:
        if _is_within(candidate, allowed_root) and is_secret_path(candidate, root=allowed_root):
            raise SandboxPolicyError(f"Access denied: '{path_str}' matches a protected secret pattern.")

    resolved = candidate.resolve(strict=False)

    blocked_reasons = _is_hard_blocked(resolved)
    # Note: WORKBENCH_DIR lives inside DATA_DIR, so allow WORKBENCH_DIR/<repo>/... explicitly below
    in_workbench = _is_within(resolved, wb_root)
    if in_workbench:
        rel_wb = resolved.relative_to(wb_root)
        if len(rel_wb.parts) >= 1 and rel_wb.parts[0] == ".meta":
            raise SandboxPolicyError("Access denied: workbench metadata directory '.meta' is protected.")
        if is_secret_path(resolved, root=wb_root):
            raise SandboxPolicyError(f"Access denied: '{path_str}' is a protected secret file.")
        return resolved

    if blocked_reasons:
        raise SandboxPolicyError(f"Access denied: {blocked_reasons[0]}")

    for allowed_root in allowed_roots:
        if _is_within(resolved, allowed_root):
            if is_secret_path(resolved, root=allowed_root):
                raise SandboxPolicyError(f"Access denied: '{path_str}' is a protected secret file.")
            return resolved

    raise SandboxPolicyError(
        f"Access denied: '{path_str}' is outside whitelisted directories and the workbench. "
        "Ask the user to whitelist the repository directory in the Sandbox tab."
    )


def validate_write_path(path_str: str) -> Path:
    """Validate a path for write access strictly inside WORKBENCH_DIR/<repo>/..."""
    raw = str(path_str or "").strip()
    if not raw:
        raise SandboxPolicyError("Write path cannot be empty.")

    wb_root = _workbench_dir().resolve(strict=False)
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = wb_root / candidate

    resolved = candidate.resolve(strict=False)
    if not _is_within(resolved, wb_root) or resolved == wb_root:
        raise SandboxPolicyError(
            f"Write denied: '{path_str}' escapes the workbench. "
            "Writes are allowed ONLY inside ./data/workbench/<repo>/."
        )

    rel = resolved.relative_to(wb_root)
    if len(rel.parts) < 2:
        raise SandboxPolicyError(
            "Write denied: writes must target a file inside ./data/workbench/<repo>/, not the workbench root."
        )
    if rel.parts[0] == ".meta":
        raise SandboxPolicyError("Write denied: workbench '.meta' directory is protected.")
    if ".git" in rel.parts:
        raise SandboxPolicyError("Write denied: direct writes inside '.git/' are not allowed; use git via sandbox_shell.")

    return resolved


def validate_repo_name(repo_name: str) -> Path:
    """Validate a workbench repository folder name and return its resolved path."""
    name = str(repo_name or "").strip()
    if not name or name in (".", "..", ".meta") or "/" in name or "\\" in name or "\x00" in name:
        raise SandboxPolicyError(f"Invalid workbench repository name: '{repo_name}'.")
    wb_root = _workbench_dir().resolve(strict=False)
    target = (wb_root / name).resolve(strict=False)
    if target.parent != wb_root:
        raise SandboxPolicyError(f"Invalid workbench repository name: '{repo_name}'.")
    return target


def _rootfs_mount_args() -> list[str]:
    args: list[str] = []
    if Path("/usr").is_dir():
        args.extend(["--ro-bind", "/usr", "/usr"])

    for link_path_str in ("/bin", "/sbin", "/lib", "/lib64"):
        p = Path(link_path_str)
        if p.is_symlink():
            target = os.readlink(p).lstrip("/")
            args.extend(["--symlink", target, link_path_str])
        elif p.is_dir():
            args.extend(["--ro-bind", link_path_str, link_path_str])

    for etc_path in (
        "/etc/ld.so.cache",
        "/etc/ssl/certs",
        "/etc/ca-certificates",
        "/etc/localtime",
    ):
        p = Path(etc_path)
        if p.exists():
            args.extend(["--ro-bind", etc_path, etc_path])
    return args


def _probe_bwrap_cmd(bwrap_bin: str) -> list[str]:
    true_bin = "/bin/true" if Path("/bin/true").exists() else "/usr/bin/true"
    cmd = [
        bwrap_bin,
        "--unshare-all",
        "--new-session",
        "--die-with-parent",
        "--clearenv",
        *_rootfs_mount_args(),
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
        "--",
        true_bin,
    ]
    return cmd


def detect_bwrap() -> dict[str, Any]:
    """Check whether bubblewrap (bwrap) exists and can create isolated user namespaces."""
    bwrap_bin = shutil.which("bwrap")
    userns_clone: int | None = None
    clone_file = Path("/proc/sys/kernel/unprivileged_userns_clone")
    if clone_file.is_file():
        try:
            userns_clone = int(clone_file.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            userns_clone = None

    if not bwrap_bin:
        return {
            "available": False,
            "binary": None,
            "version": None,
            "userns_clone": userns_clone,
            "reason": "bubblewrap (bwrap) binary not found in PATH.",
        }

    version: str | None = None
    try:
        ver_res = subprocess.run(
            [bwrap_bin, "--version"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        ver_out = (ver_res.stdout or ver_res.stderr).strip()
        if ver_out:
            version = ver_out.replace("bubblewrap", "").strip()
    except Exception as exc:
        return {
            "available": False,
            "binary": bwrap_bin,
            "version": None,
            "userns_clone": userns_clone,
            "reason": f"Failed to run bwrap --version: {exc}",
        }

    try:
        probe = subprocess.run(
            _probe_bwrap_cmd(bwrap_bin),
            capture_output=True,
            text=True,
            timeout=3.0,
            env={},
            check=False,
        )
    except Exception as exc:
        return {
            "available": False,
            "binary": bwrap_bin,
            "version": version,
            "userns_clone": userns_clone,
            "reason": f"bwrap namespace probe failed: {exc}",
        }

    if probe.returncode != 0:
        err_msg = (probe.stderr or probe.stdout or "bwrap namespace probe failed").strip()
        return {
            "available": False,
            "binary": bwrap_bin,
            "version": version,
            "userns_clone": userns_clone,
            "reason": err_msg,
        }

    return {
        "available": True,
        "binary": bwrap_bin,
        "version": version,
        "userns_clone": userns_clone,
        "reason": None,
    }


def _require_bwrap_binary() -> str:
    bwrap_bin = shutil.which("bwrap")
    if not bwrap_bin:
        raise SandboxUnavailableError(
            "Kernel sandbox (bwrap) is not installed or not in PATH. Refusing unsandboxed execution."
        )
    return bwrap_bin


def _wrap_with_prlimit(inner_cmd: list[str], cpu_seconds: int, fsize_bytes: int) -> list[str]:
    prlimit_bin = shutil.which("prlimit")
    if not prlimit_bin:
        return inner_cmd

    def _cap(lim: int, desired: int) -> int:
        if lim == resource.RLIM_INFINITY:
            return desired
        return min(lim, desired)

    _, hard_cpu = resource.getrlimit(resource.RLIMIT_CPU)
    _, hard_fsize = resource.getrlimit(resource.RLIMIT_FSIZE)
    cpu_cap = max(1, _cap(hard_cpu, cpu_seconds))
    fsize_cap = max(1024 * 1024, _cap(hard_fsize, fsize_bytes))

    return [
        prlimit_bin,
        f"--cpu={cpu_cap}",
        f"--fsize={fsize_cap}",
        "--",
        *inner_cmd,
    ]


def _scan_secret_overlays(allowed_root: Path, max_depth: int = 4) -> tuple[list[Path], list[Path]]:
    """Find secret files and sensitive subdirectories under an allowed dir up to bounded depth."""
    secret_files: list[Path] = []
    blocked_dirs: list[Path] = []

    if not allowed_root.is_dir():
        return secret_files, blocked_dirs

    hard_dirs = {p for p, _ in _hard_blocked_dirs() if p != Path("/")}
    root_depth = len(allowed_root.parts)

    for dirpath, dirnames, filenames in os.walk(allowed_root, topdown=True, followlinks=False):
        cur = Path(dirpath)
        depth = len(cur.parts) - root_depth

        kept_dirs: list[str] = []
        for dname in dirnames:
            dpath = cur / dname
            d_resolved = dpath.resolve(strict=False)
            if dname in SENSITIVE_CHILD_NAMES or d_resolved in hard_dirs or any(_is_within(d_resolved, h) for h in hard_dirs):
                blocked_dirs.append(dpath)
                continue
            if dname.lower() in ("secrets", "credentials") or fnmatch.fnmatch(dname.lower(), "*secret*") or fnmatch.fnmatch(dname.lower(), "*credentials*"):
                blocked_dirs.append(dpath)
                continue
            if dname in SKIP_WALK_DIRS:
                # Special check: mask .git/config if it embeds credentials
                if dname == ".git":
                    git_cfg = dpath / "config"
                    if git_cfg.is_file() and not git_cfg.is_symlink() and _git_config_has_credentials(git_cfg):
                        secret_files.append(git_cfg)
                continue
            if depth < max_depth:
                kept_dirs.append(dname)
        dirnames[:] = kept_dirs

        for fname in filenames:
            fpath = cur / fname
            if fpath.is_symlink():
                target = fpath.resolve(strict=False)
                if not fpath.exists() or not _is_within(target, allowed_root):
                    continue
            if not fpath.is_file():
                continue
            if is_secret_path(fpath, root=allowed_root):
                secret_files.append(fpath)
                if len(secret_files) >= _MAX_SECRET_OVERLAYS:
                    return secret_files, blocked_dirs

    return secret_files, blocked_dirs


def build_python_bwrap_cmd(
    script_path: Path,
    workspace_dir: Path | None = None,
    timeout: int = 30,
) -> list[str]:
    """Build fail-closed bwrap command for run_python (only WORKSPACE_DIR bound, zero net, zero host dirs)."""
    bwrap_bin = _require_bwrap_binary()
    ws_dir = (workspace_dir or _workspace_dir()).resolve(strict=False)
    ws_dir.mkdir(parents=True, exist_ok=True)
    script_resolved = script_path.resolve(strict=False)

    python_bin = "/usr/bin/python3" if Path("/usr/bin/python3").exists() else (shutil.which("python3") or "")
    if not python_bin:
        raise SandboxUnavailableError("System python3 interpreter not found at /usr/bin/python3.")

    inner_cmd = _wrap_with_prlimit(
        [python_bin, str(script_resolved)],
        cpu_seconds=max(5, int(timeout)),
        fsize_bytes=64 * 1024 * 1024,
    )

    return [
        bwrap_bin,
        "--unshare-all",
        "--new-session",
        "--die-with-parent",
        "--clearenv",
        *_rootfs_mount_args(),
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
        "--bind",
        str(ws_dir),
        str(ws_dir),
        "--setenv",
        "PATH",
        "/usr/bin:/bin",
        "--setenv",
        "HOME",
        str(ws_dir),
        "--setenv",
        "PYTHONUNBUFFERED",
        "1",
        "--chdir",
        str(ws_dir),
        "--",
        *inner_cmd,
    ]


def _readonly_mount_args(dirs: list[Path]) -> list[str]:
    existing_allowed = sorted(
        {d.expanduser().resolve(strict=False) for d in dirs if d.expanduser().is_dir()},
        key=lambda p: len(p.parts),
    )

    mount_args: list[str] = []
    masked_dirs: set[Path] = set()
    masked_files: set[Path] = set()

    for adir in existing_allowed:
        mount_args.extend(["--ro-bind", str(adir), str(adir)])
        sec_files, blk_dirs = _scan_secret_overlays(adir, max_depth=4)
        for bd in blk_dirs:
            if bd not in masked_dirs:
                masked_dirs.add(bd)
                mount_args.extend(["--tmpfs", str(bd)])
        for sf in sec_files:
            if sf not in masked_files:
                masked_files.add(sf)
                mount_args.extend(["--ro-bind", "/dev/null", str(sf)])

        # Mask PROJECT_ROOT/.env or .git if PROJECT_ROOT was explicitly whitelisted
        proj_root = _project_root().resolve(strict=False)
        if _is_within(proj_root, adir):
            env_file = proj_root / ".env"
            if env_file.is_file() and env_file not in masked_files:
                masked_files.add(env_file)
                mount_args.extend(["--ro-bind", "/dev/null", str(env_file)])
            for sensitive_sub in (proj_root / ".git", _data_dir().resolve(strict=False)):
                if sensitive_sub.is_dir() and sensitive_sub not in masked_dirs:
                    masked_dirs.add(sensitive_sub)
                    mount_args.extend(["--tmpfs", str(sensitive_sub)])
    return mount_args


def build_shell_bwrap_cmd(
    workbench_repo_dir: Path,
    command: str,
    timeout: int = 60,
    allowed_dirs: list[str] | None = None,
) -> list[str]:
    """Build fail-closed bwrap command for sandbox_shell (RO allowed_dirs with secret masks + RW workbench repo)."""
    bwrap_bin = _require_bwrap_binary()
    wb_repo = workbench_repo_dir.resolve(strict=False)
    if not wb_repo.is_dir():
        raise FileNotFoundError(f"Workbench repository directory does not exist: {wb_repo}")

    dirs_list = allowed_dirs if allowed_dirs is not None else load_policy().get("allowed_dirs", [])
    mount_args = _readonly_mount_args([Path(d) for d in dirs_list])

    # Bind ONLY the target workbench repository read-write
    mount_args.extend(["--bind", str(wb_repo), str(wb_repo)])

    shell_bin = "/bin/bash" if Path("/bin/bash").exists() or Path("/usr/bin/bash").exists() else "/bin/sh"
    inner_cmd = _wrap_with_prlimit(
        [shell_bin, "-c", command],
        cpu_seconds=max(5, min(int(timeout), 90)),
        fsize_bytes=256 * 1024 * 1024,
    )

    return [
        bwrap_bin,
        "--unshare-all",
        "--new-session",
        "--die-with-parent",
        "--clearenv",
        *_rootfs_mount_args(),
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
        *mount_args,
        "--setenv",
        "PATH",
        "/usr/bin:/bin",
        "--setenv",
        "HOME",
        str(wb_repo),
        "--setenv",
        "GIT_TERMINAL_PROMPT",
        "0",
        "--chdir",
        str(wb_repo),
        "--",
        *inner_cmd,
    ]


def _split_shell_segments(cmd: str) -> list[list[str]]:
    """Split a shell command into per-invocation token lists, respecting quotes."""
    lexer = shlex.shlex(cmd, posix=True, punctuation_chars=";&|\n")
    lexer.whitespace_split = True
    tokens = list(lexer)
    segments: list[list[str]] = []
    current: list[str] = []
    for tok in tokens:
        if tok in (";", "&", "&&", "|", "||", "\n"):
            if current:
                segments.append(current)
                current = []
        else:
            current.append(tok)
    if current:
        segments.append(current)
    return segments


def _is_outside_workbench_arg(arg: str, workbench_repo_dir: Path | None, allow_tmp: bool = False) -> bool:
    cleaned = arg.strip()
    if not cleaned:
        return False
    if cleaned in ("/", "/*") or cleaned == "~" or cleaned.startswith("~/") or cleaned.startswith("$HOME") or cleaned.startswith("${HOME}"):
        return True
    if allow_tmp and (cleaned == "/tmp" or cleaned.startswith("/tmp/")):
        return False

    wb_base = (workbench_repo_dir or _workbench_dir()).resolve(strict=False)
    p = Path(cleaned)
    if p.is_absolute():
        resolved = p.resolve(strict=False)
        return not _is_within(resolved, wb_base)

    # Relative path with explicit traversal check against workbench
    resolved = (wb_base / p).resolve(strict=False)
    return not _is_within(resolved, wb_base)


def validate_shell_command(cmd: str, workbench_repo_dir: Path | None = None) -> None:
    """First-layer policy filter rejecting forbidden git/system/escape commands with clear feedback."""
    raw = str(cmd or "").strip()
    if not raw:
        raise SandboxCommandError("Command cannot be empty.")

    try:
        segments = _split_shell_segments(raw)
    except ValueError as exc:
        raise SandboxCommandError(f"Invalid shell syntax: {exc}")

    for seg in segments:
        # Strip leading env assignments like FOO=bar cmd ...
        idx = 0
        while idx < len(seg) and "=" in seg[idx] and not seg[idx].startswith("-"):
            idx += 1
        args = seg[idx:]
        if not args:
            continue

        prog = Path(args[0]).name

        # Recursively check sub-shell invocations like `bash -c "..."`
        if prog in ("sh", "bash", "zsh", "dash") and len(args) >= 3:
            for i, tok in enumerate(args[1:-1], start=1):
                if tok in ("-c", "-lc", "-ic"):
                    validate_shell_command(args[i + 1], workbench_repo_dir=workbench_repo_dir)

        if prog in ("sudo", "su", "doas", "pkexec"):
            raise SandboxCommandError(
                f"Blocked privilege escalation command '{prog}'. Run normal build/test commands inside the workbench."
            )

        if prog == "git":
            _validate_git_args(args[1:], workbench_repo_dir=workbench_repo_dir)
        elif prog in ("rm", "chmod", "chown", "mv"):
            for arg in args[1:]:
                if arg.startswith("-"):
                    continue
                if _is_outside_workbench_arg(arg, workbench_repo_dir, allow_tmp=True):
                    raise SandboxCommandError(
                        f"Blocked '{prog}' targeting path '{arg}' outside the workbench. "
                        "File modifications are restricted to the workbench directory."
                    )
        elif prog == "cp":
            dest_arg: str | None = None
            non_flag_args: list[str] = []
            i = 1
            while i < len(args):
                a = args[i]
                if a in ("-t", "--target-directory") and i + 1 < len(args):
                    dest_arg = args[i + 1]
                    break
                if a.startswith("--target-directory="):
                    dest_arg = a.split("=", 1)[1]
                    break
                if not a.startswith("-"):
                    non_flag_args.append(a)
                i += 1
            if dest_arg is None and len(non_flag_args) >= 2:
                dest_arg = non_flag_args[-1]
            if dest_arg and _is_outside_workbench_arg(dest_arg, workbench_repo_dir, allow_tmp=True):
                raise SandboxCommandError(
                    f"Blocked 'cp' destination '{dest_arg}' outside the workbench."
                )


def _validate_git_args(git_args: list[str], workbench_repo_dir: Path | None) -> None:
    subcmd: str | None = None
    i = 0
    while i < len(git_args):
        tok = git_args[i]
        if tok == "-C" and i + 1 < len(git_args):
            target_dir = git_args[i + 1]
            if _is_outside_workbench_arg(target_dir, workbench_repo_dir, allow_tmp=False):
                raise SandboxCommandError(
                    f"Blocked 'git -C {target_dir}': git commands may only run inside the workbench directory."
                )
            i += 2
            continue
        if tok.startswith("-C") and len(tok) > 2:
            target_dir = tok[2:]
            if _is_outside_workbench_arg(target_dir, workbench_repo_dir, allow_tmp=False):
                raise SandboxCommandError(
                    f"Blocked 'git -C{target_dir}': git commands may only run inside the workbench directory."
                )
            i += 1
            continue
        if tok.startswith("--git-dir="):
            gd = tok.split("=", 1)[1]
            if _is_outside_workbench_arg(gd, workbench_repo_dir, allow_tmp=False):
                raise SandboxCommandError(f"Blocked 'git --git-dir={gd}' targeting outside the workbench.")
            i += 1
            continue
        if tok == "--git-dir" and i + 1 < len(git_args):
            gd = git_args[i + 1]
            if _is_outside_workbench_arg(gd, workbench_repo_dir, allow_tmp=False):
                raise SandboxCommandError(f"Blocked 'git --git-dir {gd}' targeting outside the workbench.")
            i += 2
            continue
        if tok.startswith("--work-tree="):
            wt = tok.split("=", 1)[1]
            if _is_outside_workbench_arg(wt, workbench_repo_dir, allow_tmp=False):
                raise SandboxCommandError(f"Blocked 'git --work-tree={wt}' targeting outside the workbench.")
            i += 1
            continue
        if tok == "--work-tree" and i + 1 < len(git_args):
            wt = git_args[i + 1]
            if _is_outside_workbench_arg(wt, workbench_repo_dir, allow_tmp=False):
                raise SandboxCommandError(f"Blocked 'git --work-tree {wt}' targeting outside the workbench.")
            i += 2
            continue
        if tok in ("-c", "--config-env") and i + 1 < len(git_args):
            i += 2
            continue
        if not tok.startswith("-"):
            subcmd = tok
            rest = git_args[i + 1 :]
            break
        i += 1
    else:
        rest = []

    if subcmd == "push":
        raise SandboxCommandError(
            "Blocked 'git push': never push from the sandbox. Commit in the workbench and call sandbox_handoff."
        )
    if subcmd == "rebase":
        raise SandboxCommandError(
            "Blocked 'git rebase': never rewrite history. Use 'git merge --no-edit' to integrate upstream changes."
        )
    if subcmd in ("filter-branch", "filter-repo"):
        raise SandboxCommandError(f"Blocked 'git {subcmd}': history rewriting is forbidden in the Proposal Sandbox.")
    if subcmd == "remote" and rest and rest[0] in ("add", "set-url", "remove", "rm", "rename"):
        raise SandboxCommandError(
            f"Blocked 'git remote {rest[0]}': modifying git remotes inside the sandbox is forbidden."
        )


def _is_bwrap_startup_failure(returncode: int, stderr: str) -> bool:
    if returncode == 0:
        return False
    return any(line.lstrip().startswith("bwrap:") for line in stderr.splitlines())


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    head = limit // 2
    tail = limit - head
    omitted = len(text) - limit
    return (
        text[:head]
        + f"\n[... {omitted:,} characters of output omitted here to fit the display limit. The program ran in full. ...]\n"
        + text[-tail:]
    )


async def _run_sandboxed(cmd: list[str], cwd: Path, timeout: float, timeout_msg: str) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(cwd),
        env={},
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.communicate()
        raise TimeoutError(timeout_msg)
    except asyncio.CancelledError:
        proc.kill()
        await proc.wait()
        raise

    returncode = int(proc.returncode or 0)
    stdout = stdout_b.decode("utf-8", errors="replace")
    stderr = stderr_b.decode("utf-8", errors="replace")
    if _is_bwrap_startup_failure(returncode, stderr):
        raise SandboxUnavailableError(
            f"Kernel sandbox (bwrap) failed to initialize: {stderr.strip()}. Refusing unsandboxed execution."
        )
    return returncode, stdout, stderr


async def run_python_sandboxed(
    code: str,
    workspace_dir: Path | None = None,
    timeout: int = 30,
) -> dict[str, Any]:
    """Execute Python code strictly inside a network-isolated bwrap sandbox (fail-closed)."""
    ws_dir = (workspace_dir or _workspace_dir()).resolve(strict=False)
    ws_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.NamedTemporaryFile(
        mode="w",
        suffix=".py",
        dir=ws_dir,
        delete=False,
        encoding="utf-8",
    ) as tmp:
        tmp.write(code)
        script_path = Path(tmp.name)

    try:
        cmd = build_python_bwrap_cmd(script_path, workspace_dir=ws_dir, timeout=timeout)
        returncode, stdout, stderr = await _run_sandboxed(
            cmd, ws_dir, float(timeout), f"Python execution timed out after {timeout} seconds."
        )
        return {"exit_code": returncode, "stdout": _clip(stdout, 10000), "stderr": _clip(stderr, 4000)}
    finally:
        try:
            script_path.unlink(missing_ok=True)
        except OSError:
            pass


async def sandbox_shell(repo_name: str, command: str, timeout: int = 60) -> dict[str, Any]:
    """Run a filtered shell command inside a workbench repo via fail-closed bwrap."""
    wb_repo = validate_repo_name(repo_name)
    if not wb_repo.is_dir():
        raise FileNotFoundError(
            f"Workbench '{repo_name}' does not exist. Run sandbox_setup first."
        )

    clamped_timeout = max(5, min(int(timeout or 60), 90))
    validate_shell_command(command, workbench_repo_dir=wb_repo)
    await asyncio.to_thread(_ensure_own_files, wb_repo)
    cmd = build_shell_bwrap_cmd(wb_repo, command, timeout=clamped_timeout)

    returncode, stdout, stderr = await _run_sandboxed(
        cmd, wb_repo, float(clamped_timeout + 2), f"Sandbox shell command timed out after {clamped_timeout}s."
    )
    _touch_workbench_meta(wb_repo.name)
    return {
        "repo_name": wb_repo.name,
        "cwd": str(wb_repo),
        "exit_code": returncode,
        "stdout": _clip(stdout, _MAX_SHELL_STDOUT),
        "stderr": _clip(stderr, _MAX_SHELL_STDERR),
    }


def _git_env() -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": "/nonexistent",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_TERMINAL_PROMPT": "0",
    }


def _source_mount_args(source_repo: Path) -> list[str]:
    mounts = _readonly_mount_args([source_repo])
    res = _git_run(source_repo, "rev-parse", "--git-common-dir")
    if res.returncode != 0:
        return mounts
    common = (source_repo / res.stdout.strip()).resolve(strict=False)
    if not _is_within(common, source_repo.resolve(strict=False)):
        mounts.extend(["--ro-bind", str(common), str(common)])
    cfg = common / "config"
    if _git_config_has_credentials(cfg):
        blank = _meta_dir() / "blank"
        blank.parent.mkdir(parents=True, exist_ok=True)
        blank.touch()
        mounts.extend(["--ro-bind", str(blank), str(cfg)])
    alternates = common / "objects" / "info" / "alternates"
    if alternates.is_file():
        for line in alternates.read_text(encoding="utf-8", errors="replace").splitlines():
            objects = (common / "objects" / line).resolve(strict=False)
            if line and not line.startswith("#") and objects.is_dir():
                mounts.extend(["--ro-bind", str(objects), str(objects)])
    return mounts


def _run_in_workbench(
    repo_dir: Path,
    argv: list[str],
    source_repo: Path | None = None,
    timeout: float = 30.0,
    stdout: Any = subprocess.PIPE,
) -> subprocess.CompletedProcess[str]:
    env = {**_git_env(), "PATH": "/usr/bin:/bin"}
    cmd = [
        _require_bwrap_binary(),
        "--unshare-all",
        "--new-session",
        "--die-with-parent",
        "--clearenv",
        *_rootfs_mount_args(),
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
        *(_source_mount_args(source_repo) if source_repo else []),
        "--bind",
        str(repo_dir),
        str(repo_dir),
        *(part for key, value in env.items() for part in ("--setenv", key, value)),
        "--chdir",
        str(repo_dir),
        "--",
        *argv,
    ]
    res = subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=stdout,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        timeout=timeout,
        env={},
        check=False,
    )
    if _is_bwrap_startup_failure(res.returncode, res.stderr):
        raise SandboxUnavailableError(
            f"Kernel sandbox (bwrap) failed to initialize: {res.stderr.strip()}. Refusing unsandboxed execution."
        )
    return res


def _ensure_own_files(wb_repo: Path) -> None:
    with _own_files_lock:
        meta = _load_meta(wb_repo.name)
        if meta and meta.get("own_files"):
            return
        res = _run_in_workbench(wb_repo, ["/bin/sh", "-c", _OWN_FILES_SCRIPT], timeout=600.0)
        if res.returncode != 0:
            raise SandboxUnavailableError(
                f"Workbench '{wb_repo.name}' still shares files with the source repository and could not be separated. "
                "Delete it in the Sandbox tab and set it up again."
            )
        if meta:
            meta["own_files"] = True
            _atomic_write_json(_meta_path(wb_repo.name), meta)


def _git_run(
    repo_dir: Path,
    *args: str,
    timeout: float = 30.0,
    source_repo: Path | None = None,
    stdout: Any = subprocess.PIPE,
) -> subprocess.CompletedProcess[str]:
    resolved = repo_dir.resolve(strict=False)
    wb_root = _workbench_dir().resolve(strict=False)
    if _is_within(resolved, wb_root):
        if resolved.parent == wb_root:
            _ensure_own_files(resolved)
        return _run_in_workbench(
            resolved,
            ["git", *_SAFE_GIT_FLAGS, *args],
            source_repo=source_repo,
            timeout=timeout,
            stdout=stdout,
        )
    return subprocess.run(
        ["git", *_SAFE_GIT_FLAGS, "-C", str(repo_dir), *args],
        stdout=stdout,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
        env=_git_env(),
        check=False,
    )


def _identity_args(repo_dir: Path) -> list[str]:
    args: list[str] = []
    for key in ("user.name", "user.email"):
        if _git_run(repo_dir, "config", "--get", key).returncode == 0:
            continue
        res = subprocess.run(
            ["git", "config", "--global", "--includes", "--get", key],
            capture_output=True,
            text=True,
            timeout=30.0,
            cwd="/",
            check=False,
        )
        value = res.stdout.strip()
        if res.returncode == 0 and value:
            args.extend(["-c", f"{key}={value}"])
    return args


def _git_branch(repo_dir: Path, default: str) -> str:
    res = _git_run(repo_dir, "symbolic-ref", "--short", "HEAD")
    return res.stdout.strip() if res.returncode == 0 else default


def _git_dirty(repo_dir: Path) -> bool:
    return bool(_git_run(repo_dir, "status", "--porcelain").stdout.strip())


def _git_clone_local(source_repo: Path, dest_dir: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *_SAFE_GIT_FLAGS, "clone", "--no-hardlinks", "--no-checkout", str(source_repo), str(dest_dir)],
        capture_output=True,
        text=True,
        timeout=300.0,
        env=_git_env(),
        check=False,
    )


def _dir_size_bytes(root: Path) -> int:
    total = 0
    if not root.exists():
        return 0
    for dirpath, _, filenames in os.walk(root, followlinks=False):
        for fn in filenames:
            fp = Path(dirpath) / fn
            try:
                if not fp.is_symlink():
                    total += fp.stat().st_size
            except OSError:
                pass
    return total


def _workbench_total_mb() -> float:
    wb = _workbench_dir()
    if not wb.is_dir():
        return 0.0
    return round(_dir_size_bytes(wb) / (1024 * 1024), 2)


def _meta_path(wb_name: str) -> Path:
    return _meta_dir() / f"{wb_name}.json"


def _load_meta(wb_name: str) -> dict[str, Any] | None:
    mp = _meta_path(wb_name)
    if not mp.is_file():
        return None
    try:
        data = json.loads(mp.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _load_all_meta() -> dict[str, dict[str, Any]]:
    md = _meta_dir()
    result: dict[str, dict[str, Any]] = {}
    if not md.is_dir():
        return result
    for p in sorted(md.glob("*.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                result[p.stem] = data
        except (OSError, json.JSONDecodeError):
            pass
    return result


def _save_meta(
    wb_name: str,
    source_repo: str,
    target_branch: str,
    agent_branch: str,
    own_files: bool = False,
) -> dict[str, Any]:
    existing = _load_meta(wb_name) or {}
    now = _now_iso()
    meta = {
        "name": wb_name,
        "source_repo": source_repo,
        "target_branch": target_branch,
        "agent_branch": agent_branch,
        "created_at": existing.get("created_at") or now,
        "updated_at": now,
        "own_files": own_files or bool(existing.get("own_files")),
    }
    _atomic_write_json(_meta_path(wb_name), meta)
    return meta


def _touch_workbench_meta(wb_name: str) -> None:
    meta = _load_meta(wb_name)
    if meta:
        meta["updated_at"] = _now_iso()
        _atomic_write_json(_meta_path(wb_name), meta)


def _slugify(task_slug: str) -> str:
    s = str(task_slug or "").strip().lower()
    for prefix in ("wmp/", "qwen/", "agent/"):
        if s.startswith(prefix):
            s = s[len(prefix) :]
            break
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return (s[:48].strip("-") or "task")


def _sanitize_wb_component(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip(".-")
    return cleaned or "repo"


def _resolve_workbench_name(source_repo: Path) -> str:
    src_str = str(source_repo)
    all_meta = _load_all_meta()
    for wb_name, meta in all_meta.items():
        if meta.get("source_repo") == src_str:
            return wb_name

    wb_root = _workbench_dir()
    base = _sanitize_wb_component(source_repo.name)
    if base in (".meta", ".", ".."):
        base = "repo"

    def _owns_or_free(candidate: str) -> bool:
        c_meta = all_meta.get(candidate)
        if c_meta and c_meta.get("source_repo") != src_str:
            return False
        if c_meta is None and (wb_root / candidate).exists():
            return False
        return True

    if _owns_or_free(base):
        return base

    parent = _sanitize_wb_component(source_repo.parent.name or "parent")
    disambig = f"{parent}__{base}"
    if _owns_or_free(disambig):
        return disambig

    digest = hashlib.sha1(src_str.encode("utf-8")).hexdigest()[:6]
    return f"{disambig}__{digest}"


def _inspect_repo_git(repo_dir: Path) -> dict[str, Any]:
    has_commits = _git_run(repo_dir, "rev-parse", "--verify", "HEAD").returncode == 0
    if has_commits:
        branch = _git_branch(repo_dir, "DETACHED")
        sha_res = _git_run(repo_dir, "rev-parse", "--short", "HEAD")
        head_sha = sha_res.stdout.strip() if sha_res.returncode == 0 else None
    else:
        branch = "UNBORN"
        head_sha = None
    dirty = _git_dirty(repo_dir)
    return {
        "has_commits": has_commits,
        "branch": branch,
        "head_sha": head_sha,
        "dirty": dirty,
    }


def list_repos() -> list[dict[str, Any]]:
    """Recursively discover git repositories (depth <= 3) inside whitelisted directories."""
    policy = load_policy()
    roots = _allowed_dir_roots(policy)
    all_meta = _load_all_meta()

    wb_by_source: dict[str, list[str]] = {}
    wb_root = _workbench_dir()
    for wb_name, meta in all_meta.items():
        if (wb_root / wb_name).is_dir():
            src = str(meta.get("source_repo", ""))
            wb_by_source.setdefault(src, []).append(wb_name)

    discovered: dict[str, dict[str, Any]] = {}
    for root in roots:
        if not root.is_dir():
            continue
        root_depth = len(root.parts)
        for dirpath, dirnames, _ in os.walk(root, topdown=True, followlinks=False):
            cur = Path(dirpath)
            depth = len(cur.parts) - root_depth
            if cur != root and is_secret_path(cur, root=root):
                dirnames[:] = []
                continue
            if _is_hard_blocked(cur.resolve(strict=False)):
                dirnames[:] = []
                continue

            if (cur / ".git").exists():
                resolved_repo = cur.resolve(strict=False)
                key = str(resolved_repo)
                if key not in discovered and not _is_hard_blocked(resolved_repo):
                    git_info = _inspect_repo_git(resolved_repo)
                    discovered[key] = {
                        "name": resolved_repo.name,
                        "path": key,
                        "branch": git_info["branch"],
                        "head_sha": git_info["head_sha"],
                        "dirty": git_info["dirty"],
                        "has_commits": git_info["has_commits"],
                        "active_workbenches": wb_by_source.get(key, []),
                    }
                dirnames[:] = []
                continue

            if depth >= 3:
                dirnames[:] = []
                continue
            dirnames[:] = [
                d for d in sorted(dirnames)
                if d not in SKIP_WALK_DIRS and not d.startswith(".")
            ]

    return sorted(discovered.values(), key=lambda r: (r["name"].lower(), r["path"]))


def list_workbenches() -> list[dict[str, Any]]:
    wb_root = _workbench_dir()
    if not wb_root.is_dir():
        return []

    policy = load_policy()
    prune_days = int(policy.get("prune_days", 3))
    cutoff = datetime.now(timezone.utc) - timedelta(days=prune_days)
    all_meta = _load_all_meta()
    items: list[dict[str, Any]] = []

    for child in sorted(wb_root.iterdir()):
        if child.name == ".meta" or not child.is_dir():
            continue
        wb_name = child.name
        meta = all_meta.get(wb_name) or {}
        target_branch = str(meta.get("target_branch") or "")
        agent_branch = str(meta.get("agent_branch") or "")

        dirty = False
        commits_ahead = 0
        if (child / ".git").exists():
            try:
                dirty = _git_dirty(child)
                if not agent_branch:
                    agent_branch = _git_branch(child, "")
                if target_branch and agent_branch:
                    cnt_res = _git_run(
                        child,
                        "rev-list",
                        "--count",
                        f"origin/{target_branch}..{agent_branch}",
                    )
                    if cnt_res.returncode == 0:
                        commits_ahead = int(cnt_res.stdout.strip())
            except (SandboxUnavailableError, subprocess.TimeoutExpired, ValueError):
                pass

        updated_at = meta.get("updated_at")
        stale = False
        if updated_at:
            try:
                dt = datetime.fromisoformat(updated_at)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                stale = dt < cutoff
            except ValueError:
                pass
        else:
            mtime = datetime.fromtimestamp(child.stat().st_mtime, tz=timezone.utc)
            updated_at = mtime.isoformat()
            stale = mtime < cutoff

        items.append(
            {
                "name": wb_name,
                "workbench_path": str(child),
                "source_repo": meta.get("source_repo", ""),
                "target_branch": target_branch,
                "agent_branch": agent_branch,
                "commits_ahead": commits_ahead,
                "dirty": dirty,
                "size_mb": round(_dir_size_bytes(child) / (1024 * 1024), 2),
                "created_at": meta.get("created_at") or updated_at,
                "updated_at": updated_at,
                "stale": stale,
            }
        )
    return items


def _ensure_source_repo_whitelisted(repo_path: Path) -> Path:
    resolved = repo_path.expanduser().resolve(strict=False)
    if _is_hard_blocked(resolved):
        raise SandboxPolicyError(f"Access denied: '{repo_path}' is inside a hard-blocked path.")
    if not any(_is_within(resolved, root) for root in _allowed_dir_roots()):
        raise SandboxPolicyError(
            f"Access denied: '{repo_path}' is not inside any whitelisted directory."
        )
    if not resolved.is_dir():
        raise FileNotFoundError(f"Repository directory does not exist: {resolved}")
    top_res = _git_run(resolved, "rev-parse", "--show-toplevel")
    if top_res.returncode != 0:
        raise ValueError(f"Directory is not a git repository: {resolved}")
    top_path = Path(top_res.stdout.strip()).resolve(strict=False)
    if not any(_is_within(top_path, root) for root in _allowed_dir_roots()):
        raise SandboxPolicyError(f"Git repository root '{top_path}' is outside whitelisted directories.")
    return top_path


def setup_workbench(repo_path: str, task_slug: str) -> dict[str, Any]:
    """Create or sync an isolated NVMe workbench clone for a whitelisted git repository."""
    _require_bwrap_binary()
    src = _ensure_source_repo_whitelisted(Path(repo_path))

    head_res = _git_run(src, "rev-parse", "--verify", "HEAD")
    if head_res.returncode != 0:
        return {
            "status": "empty_repo",
            "source_repo": str(src),
            "message": "Source repository has no commits yet (HEAD does not exist). Create an initial commit first.",
        }

    branch_res = _git_run(src, "symbolic-ref", "--short", "HEAD")
    if branch_res.returncode != 0:
        sha = _git_run(src, "rev-parse", "--short", "HEAD").stdout.strip()
        return {
            "status": "detached_head",
            "source_repo": str(src),
            "head_sha": sha,
            "message": f"Source repository is in detached HEAD state at {sha}. Ask the user which branch to target.",
        }
    target_branch = branch_res.stdout.strip()

    warnings: list[str] = []
    if (src / ".gitmodules").exists():
        warnings.append(
            "Repository contains .gitmodules; submodules are not initialized inside the air-gapped workbench."
        )

    source_dirty = _git_dirty(src)
    if source_dirty:
        warnings.append(
            f"Source repository has uncommitted changes; the workbench reflects only the last committed state on '{target_branch}'."
        )

    slug = _slugify(task_slug)
    agent_branch = f"wmp/{slug}"
    wb_name = _resolve_workbench_name(src)
    wb_path = _workbench_dir().resolve(strict=False) / wb_name
    policy = load_policy()

    if wb_path.exists():
        if not (wb_path / ".git").exists():
            return {
                "status": "error",
                "repo_name": wb_name,
                "message": f"Workbench path '{wb_path}' exists but is not a valid git clone.",
            }

        dirty_output = _git_run(wb_path, "status", "--porcelain").stdout.strip()
        if dirty_output:
            _git_run(wb_path, "remote", "set-url", "origin", str(src))
            _git_run(wb_path, "fetch", "origin", target_branch, source_repo=src)
            cur_branch = _git_branch(wb_path, "DETACHED")
            _save_meta(wb_name, str(src), target_branch, cur_branch)
            return {
                "status": "dirty_workbench",
                "repo_name": wb_name,
                "workbench_path": str(wb_path),
                "source_repo": str(src),
                "target_branch": target_branch,
                "agent_branch": cur_branch,
                "dirty_files": [line for line in dirty_output.splitlines() if line.strip()],
                "source_dirty": source_dirty,
                "warnings": warnings,
                "message": (
                    f"Workbench '{wb_name}' has uncommitted changes. "
                    "Do NOT discard them automatically — ask the user whether to commit, keep, or discard them."
                ),
            }

        # Clean existing workbench: fetch latest from source and merge (NEVER rebase!)
        _git_run(wb_path, "remote", "set-url", "origin", str(src))
        fetch_res = _git_run(wb_path, "fetch", "origin", source_repo=src)
        if fetch_res.returncode != 0:
            return {
                "status": "error",
                "repo_name": wb_name,
                "message": f"Failed to fetch from source repository: {fetch_res.stderr.strip()}",
            }

        cur_branch = _git_branch(wb_path, "")

        if cur_branch != agent_branch:
            has_branch = _git_run(wb_path, "rev-parse", "--verify", f"refs/heads/{agent_branch}").returncode == 0
            if has_branch:
                co_res = _git_run(wb_path, "checkout", agent_branch)
            else:
                co_res = _git_run(wb_path, "checkout", "-b", agent_branch, f"origin/{target_branch}")
            if co_res.returncode != 0:
                return {
                    "status": "error",
                    "repo_name": wb_name,
                    "message": f"Failed to checkout '{agent_branch}': {co_res.stderr.strip()}",
                }

        behind_res = _git_run(wb_path, "rev-list", "--count", f"HEAD..origin/{target_branch}")
        behind_count = int(behind_res.stdout.strip() or "0") if behind_res.returncode == 0 else 0
        synced = False
        if behind_count > 0:
            merge_res = _git_run(wb_path, "merge", "--no-edit", f"origin/{target_branch}")
            if merge_res.returncode != 0:
                conf_res = _git_run(wb_path, "diff", "--name-only", "--diff-filter=U")
                conflicted = [f for f in conf_res.stdout.splitlines() if f.strip()]
                _save_meta(wb_name, str(src), target_branch, agent_branch)
                return {
                    "status": "merge_conflict",
                    "repo_name": wb_name,
                    "workbench_path": str(wb_path),
                    "source_repo": str(src),
                    "target_branch": target_branch,
                    "agent_branch": agent_branch,
                    "conflicted_files": conflicted,
                    "conflict_output": (merge_res.stdout + "\n" + merge_res.stderr).strip(),
                    "warnings": warnings,
                    "message": (
                        f"Merging updates from 'origin/{target_branch}' into '{agent_branch}' produced conflicts inside the workbench. "
                        "Resolve the conflict markers inside the workbench, run tests, and commit the merge."
                    ),
                }
            synced = True

        _save_meta(wb_name, str(src), target_branch, agent_branch)
        return {
            "status": "ready",
            "reused": True,
            "synced_commits": behind_count if synced else 0,
            "repo_name": wb_name,
            "workbench_path": str(wb_path),
            "source_repo": str(src),
            "target_branch": target_branch,
            "agent_branch": agent_branch,
            "source_dirty": source_dirty,
            "warnings": warnings,
        }

    current_mb = _workbench_total_mb()
    max_mb = float(policy.get("max_workbench_mb", 2048))
    if current_mb >= max_mb:
        return {
            "status": "error",
            "message": (
                f"Workbench storage limit reached ({current_mb} MB / {max_mb} MB). "
                "Prune stale workbenches in the Sandbox tab before creating a new clone."
            ),
        }

    _workbench_dir().mkdir(parents=True, exist_ok=True)
    _meta_dir().mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="clone-", dir=_meta_dir()) as staging_dir:
        staged = Path(staging_dir) / wb_name
        clone_res = _git_clone_local(src, staged)
        if clone_res.returncode != 0:
            return {
                "status": "error",
                "message": f"git clone failed: {clone_res.stderr.strip()}",
            }

        _git_run(staged, "config", "user.name", "WMP Harness Sandbox")
        _git_run(staged, "config", "user.email", "sandbox@local")
        _git_run(staged, "config", "commit.gpgsign", "false")

        co_res = _git_run(staged, "checkout", "-f", "-b", agent_branch, f"origin/{target_branch}", timeout=300.0)
        if co_res.returncode != 0:
            return {
                "status": "error",
                "message": f"Failed to create branch '{agent_branch}': {co_res.stderr.strip()}",
            }
        staged.rename(wb_path)

    _save_meta(wb_name, str(src), target_branch, agent_branch, own_files=True)
    return {
        "status": "ready",
        "reused": False,
        "synced_commits": 0,
        "repo_name": wb_name,
        "workbench_path": str(wb_path),
        "source_repo": str(src),
        "target_branch": target_branch,
        "agent_branch": agent_branch,
        "source_dirty": source_dirty,
        "warnings": warnings,
    }


def sandbox_list_files(path: str, max_depth: int = 2) -> dict[str, Any]:
    """List files under a validated read path (skipping .git, node_modules, .venv, secrets)."""
    target = validate_read_path(path)
    if not target.exists():
        raise FileNotFoundError(f"Path does not exist: {path}")
    if target.is_file():
        return {
            "root": str(target),
            "entries": [{"path": target.name, "type": "file", "size": target.stat().st_size}],
            "truncated": False,
        }

    depth_cap = max(1, min(int(max_depth or 2), 5))
    wb_root = _workbench_dir().resolve(strict=False)
    secret_root = wb_root if _is_within(target, wb_root) else next(
        (r for r in _allowed_dir_roots() if _is_within(target, r)), target
    )

    entries: list[dict[str, Any]] = []
    truncated = False
    root_depth = len(target.parts)

    for dirpath, dirnames, filenames in os.walk(target, topdown=True, followlinks=False):
        cur = Path(dirpath)
        depth = len(cur.parts) - root_depth

        kept: list[str] = []
        for d in sorted(dirnames):
            if d in SKIP_WALK_DIRS:
                continue
            dp = cur / d
            dp_res = dp.resolve(strict=False)
            if _is_hard_blocked(dp_res) or is_secret_path(dp_res, root=secret_root):
                continue
            if not _is_within(dp_res, target) and not any(_is_within(dp_res, r) for r in _allowed_dir_roots()):
                continue
            rel = str(dp.relative_to(target))
            entries.append({"path": rel, "type": "dir"})
            if len(entries) >= 500:
                truncated = True
                break
            if depth + 1 < depth_cap:
                kept.append(d)
        dirnames[:] = kept
        if truncated:
            break

        for f in sorted(filenames):
            fp = cur / f
            fp_res = fp.resolve(strict=False)
            if _is_hard_blocked(fp_res) or is_secret_path(fp, root=secret_root) or is_secret_path(fp_res, root=secret_root):
                continue
            if not _is_within(fp_res, wb_root) and not any(_is_within(fp_res, r) for r in _allowed_dir_roots()):
                continue
            try:
                size = fp.stat().st_size if fp.exists() else 0
            except OSError:
                size = 0
            entries.append({"path": str(fp.relative_to(target)), "type": "file", "size": size})
            if len(entries) >= 500:
                truncated = True
                break
        if truncated:
            break

    return {"root": str(target), "entries": entries, "truncated": truncated}


def sandbox_read_file(path: str, start_line: int = 1, end_line: int = 300) -> dict[str, Any]:
    """Read a text line slice from a validated read path (blocking secrets and escaping symlinks)."""
    target = validate_read_path(path)
    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"File does not exist: {path}")

    s_line = max(1, int(start_line or 1))
    e_line = max(s_line, min(int(end_line or (s_line + 299)), s_line + 499))

    text = target.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    total = len(lines)
    sliced = lines[s_line - 1 : e_line]
    body = "\n".join(sliced)
    if len(body) > 24000:
        body = body[:24000] + "\n[...only the first 24,000 characters of these lines are shown. The file on disk is complete; read a smaller line range to see the rest...]"

    return {
        "path": str(target),
        "start_line": s_line,
        "end_line": min(e_line, total) if total else s_line,
        "total_lines": total,
        "content": body,
    }


def sandbox_write_file(path: str, content: str) -> dict[str, Any]:
    """Write text strictly inside ./data/workbench/<repo>/... (symlinks resolved, .meta & .git blocked)."""
    target = validate_write_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")

    wb_root = _workbench_dir().resolve(strict=False)
    repo_name = target.relative_to(wb_root).parts[0]
    _touch_workbench_meta(repo_name)
    return {
        "path": str(target),
        "repo_name": repo_name,
        "bytes": len(content.encode("utf-8")),
        "lines": len(content.splitlines()),
    }


def sandbox_edit_file(path: str, old_text: str, new_text: str, replace_all: bool = False) -> dict[str, Any]:
    target = validate_write_path(path)
    if not target.is_file():
        raise FileNotFoundError(f"File does not exist: {path}")
    replaced = replace_in_file(target, old_text, new_text, replace_all)
    repo_name = target.relative_to(_workbench_dir().resolve(strict=False)).parts[0]
    _touch_workbench_meta(repo_name)
    return {"path": str(target), "repo_name": repo_name, "replaced": replaced}


def prune_workbenches(all_clones: bool = False, repo_name: str | None = None) -> list[str]:
    """Delete one, stale (> prune_days), or all workbench clones and their metadata."""
    wb_root = _workbench_dir().resolve(strict=False)
    removed: list[str] = []
    if not wb_root.is_dir():
        return removed

    if repo_name:
        target = validate_repo_name(repo_name)
        meta_file = _meta_path(target.name)
        existed = target.exists() or meta_file.exists()
        if not existed:
            raise FileNotFoundError(f"Workbench '{repo_name}' not found.")
        if target.exists():
            shutil.rmtree(target)
        meta_file.unlink(missing_ok=True)
        return [target.name]

    if all_clones:
        for child in sorted(wb_root.iterdir()):
            if child.name == ".meta":
                continue
            if child.is_dir():
                shutil.rmtree(child)
                removed.append(child.name)
        md = _meta_dir()
        if md.is_dir():
            for mp in md.glob("*.json"):
                mp.unlink(missing_ok=True)
        return removed

    for wb in list_workbenches():
        if wb.get("stale"):
            target = wb_root / wb["name"]
            if target.exists():
                shutil.rmtree(target)
            _meta_path(wb["name"]).unlink(missing_ok=True)
            removed.append(wb["name"])
    return removed


def build_handoff_commands(
    source_repo: str | Path,
    workbench_path: str | Path,
    target_branch: str,
    agent_branch: str,
) -> str:
    """Programmatically compose shell-quoted git review & merge commands (never destructive)."""
    q_src = shlex.quote(str(source_repo))
    q_wb = shlex.quote(str(workbench_path))
    q_target = shlex.quote(target_branch)
    q_branch = shlex.quote(agent_branch)
    q_switch_msg = shlex.quote(f"Switch to {target_branch} first")

    return (
        f"# 1. Verify you are on '{target_branch}' and fetch the proposed branch\n"
        f'[ "$(git -C {q_src} symbolic-ref --short HEAD)" = {q_target} ] || {{ echo {q_switch_msg}; exit 1; }}\n'
        f"git -C {q_src} fetch {q_wb} {q_branch}\n"
        f"git -C {q_src} diff {q_target}...FETCH_HEAD\n\n"
        f"# 2. If the diff looks right, merge it (this merges into '{target_branch}')\n"
        f"git -C {q_src} merge FETCH_HEAD\n\n"
        f"# Note: If anything goes wrong or conflicts occur, paste the git output back to the assistant instead of improvising."
    )


def _load_workbench_for_handoff(repo_name: str) -> tuple[Path, Path, dict[str, Any]]:
    wb_path = validate_repo_name(repo_name)
    if not wb_path.is_dir() or not (wb_path / ".git").exists():
        raise FileNotFoundError(f"Workbench '{repo_name}' does not exist.")

    meta = _load_meta(wb_path.name)
    if not meta or not meta.get("source_repo") or not meta.get("target_branch"):
        raise FileNotFoundError(f"Workbench metadata for '{repo_name}' is missing.")

    source_repo = _ensure_source_repo_whitelisted(Path(meta["source_repo"]))
    return wb_path, source_repo, meta


def _collect_handoff_git_data(
    wb_path: Path,
    source_repo: Path,
    meta: dict[str, Any],
    include_full_diff: bool = False,
) -> dict[str, Any]:
    target_branch = str(meta["target_branch"])
    agent_branch = str(meta.get("agent_branch") or "")
    if not agent_branch:
        agent_branch = _git_branch(wb_path, "HEAD")

    # Safely refresh workbench origin refs from source_repo (never mutates source_repo)
    _git_run(wb_path, "remote", "set-url", "origin", str(source_repo))
    _git_run(wb_path, "fetch", "origin", target_branch, source_repo=source_repo)

    wb_dirty = _git_dirty(wb_path)

    log_res = _git_run(
        wb_path,
        "log",
        "--format=%h%x00%s",
        f"origin/{target_branch}..{agent_branch}",
    )
    commits: list[dict[str, str]] = []
    if log_res.returncode == 0:
        for line in log_res.stdout.splitlines():
            if "\x00" in line:
                sha, subj = line.split("\x00", 1)
                commits.append({"sha": sha.strip(), "subject": subj.strip()})

    stat_res = _git_run(wb_path, "diff", "--no-ext-diff", "--no-textconv", "--stat", f"origin/{target_branch}...{agent_branch}")
    diff_stat = stat_res.stdout.strip() if stat_res.returncode == 0 else ""

    diff_text = ""
    diff_truncated = False
    if include_full_diff:
        diff_res = _git_run(wb_path, "diff", "--no-ext-diff", "--no-textconv", f"origin/{target_branch}...{agent_branch}")
        raw_diff = diff_res.stdout if diff_res.returncode == 0 else ""
        if len(raw_diff) > _MAX_DIFF_CHARS:
            diff_text = raw_diff[:_MAX_DIFF_CHARS] + "\n\n[...diff truncated...]"
            diff_truncated = True
        else:
            diff_text = raw_diff

    current_source_branch = _git_branch(source_repo, "DETACHED")
    branch_matches = current_source_branch == target_branch
    source_dirty = _git_dirty(source_repo)

    warnings: list[str] = []
    if not branch_matches:
        warnings.append(
            f"Source repo is currently on '{current_source_branch}', but this handoff targets '{target_branch}'."
        )
    if source_dirty:
        warnings.append("Source repo has uncommitted working-tree changes.")

    commands = build_handoff_commands(source_repo, wb_path, target_branch, agent_branch)
    return {
        "repo_name": wb_path.name,
        "source_repo": str(source_repo),
        "workbench_path": str(wb_path),
        "target_branch": target_branch,
        "current_source_branch": current_source_branch,
        "branch_matches": branch_matches,
        "agent_branch": agent_branch,
        "workbench_dirty": wb_dirty,
        "commits": commits,
        "diff_stat": diff_stat,
        "diff": diff_text,
        "diff_truncated": diff_truncated,
        "source_dirty": source_dirty,
        "warnings": warnings,
        "commands": commands,
    }


def sandbox_handoff(
    repo_name: str,
    summary: str,
    tests_ran: bool,
    test_notes: str,
) -> dict[str, Any]:
    """Validate clean committed workbench state and emit structured handoff card JSON."""
    wb_path, source_repo, meta = _load_workbench_for_handoff(repo_name)

    if (wb_path / ".git" / "MERGE_HEAD").exists():
        raise SandboxError(
            "Workbench has an unresolved merge in progress. Resolve conflicts and commit before calling sandbox_handoff."
        )

    if _git_dirty(wb_path):
        raise SandboxError(
            f"Workbench '{wb_path.name}' still has uncommitted changes. Stage and commit (or revert) them inside the workbench before handoff."
        )

    data = _collect_handoff_git_data(wb_path, source_repo, meta, include_full_diff=False)
    if not data["commits"]:
        raise SandboxError(
            f"Workbench branch '{data['agent_branch']}' has 0 commits ahead of '{data['target_branch']}'. "
            "Commit your changes before calling sandbox_handoff."
        )

    _touch_workbench_meta(wb_path.name)
    return {
        "handoff_card": True,
        "repo_name": data["repo_name"],
        "source_repo": data["source_repo"],
        "workbench_path": data["workbench_path"],
        "target_branch": data["target_branch"],
        "current_source_branch": data["current_source_branch"],
        "branch_matches": data["branch_matches"],
        "agent_branch": data["agent_branch"],
        "summary": str(summary or "").strip(),
        "tests_ran": bool(tests_ran),
        "test_notes": str(test_notes or "").strip(),
        "commits": data["commits"],
        "diff_stat": data["diff_stat"],
        "source_dirty": data["source_dirty"],
        "warnings": data["warnings"],
        "commands": data["commands"],
    }


def get_handoff_diff(repo_name: str) -> dict[str, Any]:
    """Compute safe read-only diff and live source repo status for the human Diff & Merge modal."""
    wb_path, source_repo, meta = _load_workbench_for_handoff(repo_name)
    return _collect_handoff_git_data(wb_path, source_repo, meta, include_full_diff=True)


def _import_agent_branch(
    wb_path: Path,
    source_repo: Path,
    target_branch: str,
    agent_branch: str,
) -> tuple[str, str]:
    ref = f"refs/heads/{agent_branch}"
    tip_res = _git_run(wb_path, "rev-parse", "--verify", f"{ref}^{{commit}}")
    commit_id = tip_res.stdout.strip()
    if tip_res.returncode != 0 or not _COMMIT_ID_RE.fullmatch(commit_id):
        return "", tip_res.stderr.strip() or "the branch does not exist."
    if _git_run(source_repo, "cat-file", "-e", f"{commit_id}^{{commit}}").returncode == 0:
        return commit_id, ""

    _git_run(wb_path, "remote", "set-url", "origin", str(source_repo))
    _git_run(wb_path, "fetch", "origin", target_branch, source_repo=source_repo)
    with tempfile.TemporaryDirectory(prefix="merge-", dir=_meta_dir()) as tmp_dir:
        bundle = Path(tmp_dir) / "branch.bundle"
        with bundle.open("wb") as fh:
            bundle_res = _git_run(
                wb_path,
                "bundle",
                "create",
                "-",
                ref,
                f"^refs/remotes/origin/{target_branch}",
                timeout=300.0,
                stdout=fh,
            )
        if bundle_res.returncode != 0:
            return "", bundle_res.stderr.strip() or "git bundle failed."
        fetch_res = _git_run(source_repo, "fetch", "--no-tags", str(bundle), ref, timeout=300.0)
        if fetch_res.returncode != 0:
            return "", fetch_res.stderr.strip() or "git fetch failed."
    return commit_id, ""


def merge_handoff(
    repo_name: str,
    confirm: bool = False,
    allow_dirty: bool = False,
) -> dict[str, Any]:
    """Human-only merge endpoint logic: fetches workbench branch and merges cleanly or aborts on conflict."""
    if not confirm:
        return {
            "status_code": 400,
            "merged": False,
            "message": "Human confirmation (confirm=true) is required before merging.",
        }

    wb_path, source_repo, meta = _load_workbench_for_handoff(repo_name)
    target_branch = str(meta["target_branch"])
    agent_branch = str(meta.get("agent_branch") or "")
    if not agent_branch:
        agent_branch = _git_branch(wb_path, "")

    if _git_dirty(wb_path):
        return {
            "status_code": 409,
            "merged": False,
            "conflict": False,
            "message": "Workbench has uncommitted changes; commit or clean them inside the workbench before merging.",
        }

    current_source_branch = _git_branch(source_repo, "DETACHED")
    if current_source_branch != target_branch:
        return {
            "status_code": 409,
            "merged": False,
            "conflict": False,
            "branch_mismatch": True,
            "current_source_branch": current_source_branch,
            "target_branch": target_branch,
            "message": (
                f"Source repository is on '{current_source_branch}', expected '{target_branch}'. "
                f"Switch back to '{target_branch}' before merging."
            ),
        }

    source_dirty = _git_dirty(source_repo)
    if source_dirty and not allow_dirty:
        return {
            "status_code": 409,
            "merged": False,
            "conflict": False,
            "source_dirty": True,
            "message": (
                "Source repository has uncommitted changes. Commit/stash them first, or confirm allow_dirty=true."
            ),
        }

    commit_id, fetch_error = _import_agent_branch(wb_path, source_repo, target_branch, agent_branch)
    if fetch_error:
        return {
            "status_code": 409,
            "merged": False,
            "conflict": False,
            "message": f"Failed to fetch '{agent_branch}' from workbench: {fetch_error}",
        }

    merge_msg = f"Merge branch '{agent_branch}' of {wb_path}"
    merge_res = _git_run(source_repo, *_identity_args(source_repo), "merge", "--no-edit", "-m", merge_msg, commit_id)
    if merge_res.returncode != 0:
        conflict_output = "\n".join(
            part for part in (merge_res.stdout.strip(), merge_res.stderr.strip()) if part
        )
        conflicted = bool(_git_run(source_repo, "ls-files", "--unmerged").stdout.strip())
        # Immediately abort merge so user repo stays untouched!
        _git_run(source_repo, "merge", "--abort")
        if not conflicted:
            return {
                "status_code": 409,
                "merged": False,
                "conflict": False,
                "output": conflict_output,
                "message": "Git couldn't merge the changes. Your repo is unchanged.",
            }
        return {
            "status_code": 409,
            "merged": False,
            "conflict": True,
            "conflict_output": conflict_output,
            "message": "Merge conflicted and was safely aborted — your source repository is untouched.",
        }

    sha_res = _git_run(source_repo, "rev-parse", "--short", "HEAD")
    commit_sha = sha_res.stdout.strip() if sha_res.returncode == 0 else ""
    return {
        "status_code": 200,
        "merged": True,
        "commit": commit_sha,
        "target_branch": target_branch,
        "agent_branch": agent_branch,
        "message": f"Merged '{agent_branch}' into '{target_branch}' ({commit_sha}).",
    }


def get_sandbox_status() -> dict[str, Any]:
    policy = load_policy()
    classified_dirs = [classify_directory(d) for d in policy["allowed_dirs"]]
    return {
        "bwrap": detect_bwrap(),
        "workbench_dir": str(_workbench_dir()),
        "workbench_size_mb": _workbench_total_mb(),
        "max_workbench_mb": policy["max_workbench_mb"],
        "prune_days": policy["prune_days"],
        "allowed_dirs": classified_dirs,
        "repos": list_repos(),
        "workbenches": list_workbenches(),
        "secret_mask_patterns": list(SECRET_FILE_PATTERNS),
    }


def get_sandbox_summary() -> dict[str, Any]:
    policy = load_policy()
    classified_dirs = [classify_directory(d) for d in policy["allowed_dirs"]]
    root = _workbench_dir()
    count = sum(1 for child in root.iterdir() if child.name != ".meta" and child.is_dir()) if root.is_dir() else 0
    return {
        "bwrap_available": bool(detect_bwrap().get("available")),
        "allowed_dir_count": len(classified_dirs),
        "high_risk_count": sum(1 for d in classified_dirs if d["risk"] == "warn"),
        "workbench_count": count,
    }
