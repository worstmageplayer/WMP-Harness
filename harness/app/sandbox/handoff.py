import shlex
from pathlib import Path
from typing import Any

from .common import SandboxError
from .git import git_branch, git_dirty, git_run
from .meta import load_meta, touch_meta
from .paths import validate_repo_name
from .workbenches import allowed_source_repo

MAX_DIFF_CHARS = 200_000
DIFF = ("diff", "--no-ext-diff", "--no-textconv")


def build_handoff_commands(
    source_repo: str | Path,
    workbench_path: str | Path,
    target_branch: str,
    agent_branch: str,
) -> str:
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


def open_handoff(repo_name: str) -> tuple[Path, Path, dict[str, Any]]:
    workbench = validate_repo_name(repo_name)
    if not (workbench / ".git").exists():
        raise FileNotFoundError(f"Workbench '{repo_name}' does not exist.")
    meta = load_meta(workbench.name)
    if not meta or not meta.get("source_repo") or not meta.get("target_branch"):
        raise FileNotFoundError(f"Workbench metadata for '{repo_name}' is missing.")
    return workbench, allowed_source_repo(Path(meta["source_repo"])), meta


def fetch_target(workbench: Path, source_repo: Path, target_branch: str) -> None:
    git_run(workbench, "remote", "set-url", "origin", str(source_repo))
    git_run(workbench, "fetch", "origin", target_branch, source_repo=source_repo)


def _commits(workbench: Path, revisions: str) -> list[dict[str, str]]:
    res = git_run(workbench, "log", "--format=%h%x00%s", revisions)
    lines = res.stdout.splitlines() if res.returncode == 0 else []
    pairs = (line.split("\x00", 1) for line in lines if "\x00" in line)
    return [{"sha": sha.strip(), "subject": subject.strip()} for sha, subject in pairs]


def _describe_handoff(workbench: Path, source_repo: Path, meta: dict[str, Any]) -> dict[str, Any]:
    target = str(meta["target_branch"])
    agent = str(meta.get("agent_branch") or "") or git_branch(workbench, "HEAD")
    fetch_target(workbench, source_repo, target)

    stat = git_run(workbench, *DIFF, "--stat", f"origin/{target}...{agent}")
    current = git_branch(source_repo, "DETACHED")
    source_dirty = git_dirty(source_repo)
    warnings = []
    if current != target:
        warnings.append(f"Source repo is currently on '{current}', but this handoff targets '{target}'.")
    if source_dirty:
        warnings.append("Source repo has uncommitted working-tree changes.")
    return {
        "repo_name": workbench.name,
        "source_repo": str(source_repo),
        "workbench_path": str(workbench),
        "target_branch": target,
        "current_source_branch": current,
        "branch_matches": current == target,
        "agent_branch": agent,
        "commits": _commits(workbench, f"origin/{target}..{agent}"),
        "diff_stat": stat.stdout.strip() if stat.returncode == 0 else "",
        "source_dirty": source_dirty,
        "warnings": warnings,
        "commands": build_handoff_commands(source_repo, workbench, target, agent),
    }


def sandbox_handoff(repo_name: str, summary: str, tests_ran: bool, test_notes: str) -> dict[str, Any]:
    workbench, source_repo, meta = open_handoff(repo_name)
    if (workbench / ".git" / "MERGE_HEAD").exists():
        raise SandboxError(
            "Workbench has an unresolved merge in progress. Resolve conflicts and commit before calling sandbox_handoff."
        )
    if git_dirty(workbench):
        raise SandboxError(
            f"Workbench '{workbench.name}' still has uncommitted changes. Stage and commit (or revert) them inside the workbench before handoff."
        )
    data = _describe_handoff(workbench, source_repo, meta)
    if not data["commits"]:
        raise SandboxError(
            f"Workbench branch '{data['agent_branch']}' has 0 commits ahead of '{data['target_branch']}'. "
            "Commit your changes before calling sandbox_handoff."
        )
    touch_meta(workbench.name)
    return {
        "handoff_card": True,
        **data,
        "summary": str(summary or "").strip(),
        "tests_ran": bool(tests_ran),
        "test_notes": str(test_notes or "").strip(),
    }


def get_handoff_diff(repo_name: str) -> dict[str, Any]:
    workbench, source_repo, meta = open_handoff(repo_name)
    data = _describe_handoff(workbench, source_repo, meta)
    res = git_run(workbench, *DIFF, f"origin/{data['target_branch']}...{data['agent_branch']}")
    diff = res.stdout if res.returncode == 0 else ""
    truncated = len(diff) > MAX_DIFF_CHARS
    if truncated:
        diff = diff[:MAX_DIFF_CHARS] + "\n\n[...diff truncated...]"
    return {**data, "workbench_dirty": git_dirty(workbench), "diff": diff, "diff_truncated": truncated}
