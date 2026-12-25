import json
from pathlib import Path
from typing import Any

from .. import config
from ..atomic_files import write_json
from .common import is_within, resolved, workbench_root
from .secret_files import SENSITIVE_CHILD_NAMES

HARD_BLOCKED_SYSTEM_ROOTS = (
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
SENSITIVE_HOME_REL_DIRS = (
    ".ssh",
    ".gnupg",
    ".aws",
    ".azure",
    ".gcloud",
    ".kube",
    ".docker",
    ".password-store",
    ".mozilla",
    ".librewolf",
    ".waterfox",
    ".zen",
    ".thunderbird",
    ".var/app",
    "snap",
    ".local/share/keyrings",
    ".local/share/kwalletd",
    ".local/share/evolution",
    ".local/share/geary",
    ".local/share/TelegramDesktop",
    ".config/gh",
    ".config/gcloud",
    ".config/rclone",
    ".config/op",
    ".config/chromium",
    ".config/google-chrome",
    ".config/google-chrome-beta",
    ".config/google-chrome-unstable",
    ".config/BraveSoftware",
    ".config/microsoft-edge",
    ".config/vivaldi",
    ".config/opera",
    ".config/evolution",
    ".config/keepassxc",
    ".config/Bitwarden",
    ".config/1Password",
    ".config/Signal",
    ".config/Element",
    ".config/discord",
    ".config/Slack",
)
HIGH_RISK_HOME_REL_DIRS = (
    "Documents",
    "Downloads",
    "Desktop",
    ".config",
    ".local",
    "Pictures",
    "Videos",
)
DEFAULT_POLICY = {
    "allowed_dirs": [],
    "max_workbench_mb": 2048,
    "prune_days": 3,
}
POLICY_MINIMUMS = {"max_workbench_mb": 64, "prune_days": 1}


def _clean_dirs(entries: list[Any]) -> list[str]:
    paths = (entry.get("path") if isinstance(entry, dict) else entry for entry in entries)
    return list(dict.fromkeys(str(resolved(path)) for path in paths if isinstance(path, str) and path.strip()))


def _whole_number(value: Any, minimum: int, fallback: int) -> int:
    try:
        return max(minimum, int(value))
    except (TypeError, ValueError):
        return fallback


def load_policy() -> dict[str, Any]:
    try:
        raw = json.loads(Path(config.SANDBOX_POLICY_PATH).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    return {
        "allowed_dirs": _clean_dirs(raw.get("allowed_dirs") or []),
        **{
            key: _whole_number(raw.get(key, DEFAULT_POLICY[key]), minimum, DEFAULT_POLICY[key])
            for key, minimum in POLICY_MINIMUMS.items()
        },
    }


def save_policy(policy: dict[str, Any]) -> dict[str, Any]:
    normalized = {
        "allowed_dirs": list(dict.fromkeys(str(p) for p in (policy.get("allowed_dirs") or []))),
        **{key: max(minimum, int(policy.get(key, DEFAULT_POLICY[key]))) for key, minimum in POLICY_MINIMUMS.items()},
    }
    write_json(Path(config.SANDBOX_POLICY_PATH), normalized)
    return normalized


def allowed_roots() -> list[Path]:
    return [resolved(d) for d in load_policy()["allowed_dirs"]]


def hard_blocked_dirs() -> list[tuple[Path, str]]:
    blocked: list[tuple[Path, str]] = []
    for root in HARD_BLOCKED_SYSTEM_ROOTS:
        path, real = Path(root), resolved(root)
        blocked.append((path, f"System root '{root}' is hard-blocked."))
        if real != path:
            blocked.append((real, f"System path '{root}' ({real}) is hard-blocked."))

    home = resolved(Path.home())
    for rel in SENSITIVE_HOME_REL_DIRS:
        blocked.append((resolved(home / rel), f"Sensitive user directory '~/{rel}' is hard-blocked."))

    data = resolved(config.DATA_DIR)
    blocked.append((data, "Harness data directory is hard-blocked."))
    for path, name in ((workbench_root(), "workbench"), (resolved(config.WORKSPACE_DIR), "workspace")):
        if not is_within(path, data):
            blocked.append((path, f"Harness {name} directory is hard-blocked."))

    project = resolved(config.PROJECT_ROOT)
    blocked.append((project / ".git", "Harness '.git' directory is hard-blocked."))
    blocked.append((project / ".env", "Harness '.env' secrets file/path is hard-blocked."))
    return blocked


def blocked_reasons_for(path: Path) -> list[str]:
    top = Path("/")
    reasons = [
        reason
        for blocked, reason in hard_blocked_dirs()
        if (path == top if blocked == top else is_within(path, blocked))
    ]
    return list(dict.fromkeys(reasons))


def _home_warnings(path: Path) -> list[str]:
    home = resolved(Path.home())
    warnings: list[str] = []
    if path == home:
        warnings.append(
            "Whitelisting your entire home directory exposes broad personal files (though sensitive dirs like ~/.ssh and ~/.gnupg remain blocked)."
        )
    elif home.parent != Path("/") and path == home.parent:
        warnings.append("Whitelisting /home encompasses user home directories across the machine.")

    for rel in HIGH_RISK_HOME_REL_DIRS:
        target = resolved(home / rel)
        if rel in (".config", ".local"):
            if is_within(path, target):
                warnings.append(f"Directory '~/{rel}' frequently stores application tokens and local state.")
        elif path == target:
            warnings.append(f"Directory '~/{rel}' is a broad personal folder that may contain private files.")
    if not warnings and is_within(path, home):
        hidden = next((part for part in path.relative_to(home).parts if part.startswith(".")), "")
        if hidden:
            warnings.append(f"'{hidden}' is a hidden folder. Apps often keep private data and tokens in these.")
    return warnings


def _sensitive_children(path: Path) -> list[str]:
    try:
        return sorted(child.name for child in path.iterdir() if child.name in SENSITIVE_CHILD_NAMES)
    except OSError:
        return []


def _warnings_for(path: Path) -> list[str]:
    warnings = _home_warnings(path)
    if is_within(path, resolved(config.PROJECT_ROOT)):
        warnings.append(
            "Directory is inside the WMP Harness repository (.env and data/ remain masked, and it contains harness code/scripts)."
        )
    sensitive = _sensitive_children(path)
    if sensitive:
        warnings.append(
            f"Directory directly contains sensitive subdirectories ({', '.join(sensitive)}) which will remain masked."
        )
    return list(dict.fromkeys(warnings))


def classify_directory(path_str: str) -> dict[str, Any]:
    raw = str(path_str or "").strip()
    if not raw:
        raise ValueError("Directory path cannot be empty.")

    path = resolved(raw)
    blocked = blocked_reasons_for(path)
    warnings = [] if blocked else _warnings_for(path)
    return {
        "path": str(path),
        "allowed": not blocked,
        "risk": "blocked" if blocked else "warn" if warnings else "safe",
        "reasons": blocked or warnings or ["Specific project directory with no high-risk indicators."],
        "exists": path.is_dir(),
    }


def add_allowed_dir(path_str: str, confirm_risky: bool = False) -> dict[str, Any]:
    info = classify_directory(path_str)
    if info["risk"] == "blocked":
        return {"ok": False, "status_code": 403, **info}
    if not info["exists"]:
        reasons = ["Directory does not exist or is not a directory."]
        return {"ok": False, "status_code": 400, **info, "reasons": reasons}
    if info["risk"] == "warn" and not confirm_risky:
        return {"ok": False, "status_code": 409, "requires_confirm": True, **info}

    policy = load_policy()
    if info["path"] not in policy["allowed_dirs"]:
        policy["allowed_dirs"].append(info["path"])
        save_policy(policy)
    return {"ok": True}


def remove_allowed_dir(path_str: str) -> bool:
    raw = str(path_str or "").strip()
    if not raw:
        return False
    policy = load_policy()
    kept = [d for d in policy["allowed_dirs"] if d not in (raw, str(resolved(raw)))]
    if len(kept) == len(policy["allowed_dirs"]):
        return False
    save_policy({**policy, "allowed_dirs": kept})
    return True
