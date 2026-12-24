from pathlib import Path

from .common import SandboxPolicyError, is_within, resolved, workbench_root
from .policy import allowed_roots, blocked_reasons_for
from .secret_files import SENSITIVE_CHILD_NAMES, has_secret_name, is_secret_path


def _candidate(path_str: str, action: str) -> Path:
    raw = str(path_str or "").strip()
    if not raw:
        raise SandboxPolicyError(f"{action} path cannot be empty.")
    return workbench_root() / Path(raw).expanduser()


def _looks_secret(path: Path, roots: list[Path]) -> bool:
    if has_secret_name(path.name) or any(part in SENSITIVE_CHILD_NAMES for part in path.parts[:-1]):
        return True
    return any(is_within(path, root) and is_secret_path(path, root=root) for root in roots)


def validate_read_path(path_str: str) -> Path:
    candidate = _candidate(path_str, "Read")
    workbench, allowed = workbench_root(), allowed_roots()
    if _looks_secret(candidate, [workbench, *allowed]):
        raise SandboxPolicyError(f"Access denied: '{path_str}' matches a protected secret pattern.")

    path = resolved(candidate)
    in_workbench = is_within(path, workbench)
    if in_workbench and path.relative_to(workbench).parts[:1] == (".meta",):
        raise SandboxPolicyError("Access denied: workbench metadata directory '.meta' is protected.")
    blocked = [] if in_workbench else blocked_reasons_for(path)
    if blocked:
        raise SandboxPolicyError(f"Access denied: {blocked[0]}")

    root = next((root for root in [workbench, *allowed] if is_within(path, root)), None)
    if root is None:
        raise SandboxPolicyError(
            f"Access denied: '{path_str}' is outside whitelisted directories and the workbench. "
            "Ask the user to whitelist the repository directory in the Sandbox tab."
        )
    if is_secret_path(path, root=root):
        raise SandboxPolicyError(f"Access denied: '{path_str}' is a protected secret file.")
    return path


def validate_write_path(path_str: str) -> Path:
    path, root = resolved(_candidate(path_str, "Write")), workbench_root()
    if not is_within(path, root) or path == root:
        raise SandboxPolicyError(
            f"Write denied: '{path_str}' escapes the workbench. "
            "Writes are allowed ONLY inside ./data/workbench/<repo>/."
        )

    parts = path.relative_to(root).parts
    if len(parts) < 2:
        raise SandboxPolicyError(
            "Write denied: writes must target a file inside ./data/workbench/<repo>/, not the workbench root."
        )
    if parts[0] == ".meta":
        raise SandboxPolicyError("Write denied: workbench '.meta' directory is protected.")
    if ".git" in parts:
        raise SandboxPolicyError("Write denied: direct writes inside '.git/' are not allowed; use git via sandbox_shell.")

    return path


def validate_repo_name(repo_name: str) -> Path:
    name = str(repo_name or "").strip()
    if not name or name in (".", "..", ".meta") or "/" in name or "\\" in name or "\x00" in name:
        raise SandboxPolicyError(f"Invalid workbench repository name: '{repo_name}'.")
    target = resolved(workbench_root() / name)
    if target.parent != workbench_root():
        raise SandboxPolicyError(f"Invalid workbench repository name: '{repo_name}'.")
    return target
