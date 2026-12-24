from typing import Any

from .bwrap import detect_bwrap
from .common import workbench_dir
from .policy import classify_directory, load_policy
from .repos import list_repos
from .secret_files import SECRET_FILE_PATTERNS
from .workbenches import list_workbenches, total_size_mb, workbench_folders


def get_sandbox_status() -> dict[str, Any]:
    policy = load_policy()
    return {
        "bwrap": detect_bwrap(),
        "workbench_dir": str(workbench_dir()),
        "workbench_size_mb": total_size_mb(),
        "max_workbench_mb": policy["max_workbench_mb"],
        "prune_days": policy["prune_days"],
        "allowed_dirs": [classify_directory(d) for d in policy["allowed_dirs"]],
        "repos": list_repos(),
        "workbenches": list_workbenches(),
        "secret_mask_patterns": list(SECRET_FILE_PATTERNS),
    }


def get_sandbox_summary() -> dict[str, Any]:
    risks = [classify_directory(d)["risk"] for d in load_policy()["allowed_dirs"]]
    return {
        "bwrap_available": detect_bwrap()["available"],
        "allowed_dir_count": len(risks),
        "high_risk_count": risks.count("warn"),
        "workbench_count": len(workbench_folders()),
    }
