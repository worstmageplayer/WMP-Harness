import os
import shlex
from pathlib import Path
from typing import Any

from .common import SandboxError, meta_dir, resolved
from .git import git_branch, git_dirty
from .meta import load_meta, touch_meta
from .paths import validate_repo_name
from .review import REVIEW_REF, Review, fetch_target, has_commit, open_review
from .workbenches import allowed_source_repo

MAX_DIFF_CHARS = 200_000
DIFF = ("diff", "--no-ext-diff", "--no-textconv")


def _export_path(name: str) -> Path:
    return resolved(meta_dir()) / f"{name}.bundle"


def _export(review: Review, name: str) -> Path | None:
    path = _export_path(name)
    if has_commit(review.source_repo, review.commit):
        path.unlink(missing_ok=True)
        return None
    review.git("bundle", "create", "export.bundle", REVIEW_REF, f"^{review.base}")
    os.replace(review.folder / "export.bundle", path)
    return path


def build_handoff_commands(source_repo: Path, exported: Path | None, target_branch: str, commit: str) -> str:
    git = f"git -C {shlex.quote(str(source_repo))}"
    target = shlex.quote(target_branch)
    fetch = f"{git} fetch {shlex.quote(str(exported))} {REVIEW_REF}\n" if exported else ""
    return (
        f"# 1. Check that you are on '{target_branch}' and look at the changes\n"
        f'[ "$({git} symbolic-ref --short HEAD)" = {target} ] || {{ echo {shlex.quote(f"Switch to {target_branch} first")}; exit 1; }}\n'
        f"{fetch}"
        f"{git} diff {target}...{commit}\n\n"
        f"# 2. If they look right, merge them into '{target_branch}'\n"
        f"{git} merge {commit}\n\n"
        "# If anything goes wrong, paste the git output back to the assistant."
    )


def open_handoff(repo_name: str) -> tuple[Path, Path, dict[str, Any]]:
    workbench = validate_repo_name(repo_name)
    if not (workbench / ".git").exists():
        raise FileNotFoundError(f"Workbench '{repo_name}' does not exist.")
    meta = load_meta(workbench.name)
    if not meta or not meta.get("source_repo") or not meta.get("target_branch"):
        raise FileNotFoundError(f"Workbench metadata for '{repo_name}' is missing.")
    return workbench, allowed_source_repo(Path(meta["source_repo"])), meta


def _commits(review: Review) -> list[dict[str, str]]:
    lines = review.git("log", "--format=%h%x00%s", f"{review.base}..{review.commit}").splitlines()
    pairs = (line.split("\x00", 1) for line in lines if "\x00" in line)
    return [{"sha": sha.strip(), "subject": subject.strip()} for sha, subject in pairs]


def _describe_handoff(
    workbench: Path, source_repo: Path, meta: dict[str, Any], with_diff: bool = False
) -> dict[str, Any]:
    target = str(meta["target_branch"])
    agent = str(meta.get("agent_branch") or "") or git_branch(workbench, "HEAD")
    fetch_target(workbench, source_repo, target)

    current = git_branch(source_repo, "DETACHED")
    source_dirty = git_dirty(source_repo)
    warnings = []
    if current != target:
        warnings.append(f"Source repo is currently on '{current}', but this handoff targets '{target}'.")
    if source_dirty:
        warnings.append("Source repo has uncommitted working-tree changes.")
    with open_review(workbench, source_repo, agent, target) as review:
        changes = f"{review.base}...{review.commit}"
        shown = {
            "commit": review.commit,
            "commits": _commits(review),
            "diff_stat": review.git(*DIFF, "--stat", changes).strip(),
            "commands": build_handoff_commands(source_repo, _export(review, workbench.name), target, review.commit),
        }
        if with_diff:
            shown["diff"] = review.git(*DIFF, changes, clip=4 * MAX_DIFF_CHARS + 4)
    return {
        "repo_name": workbench.name,
        "source_repo": str(source_repo),
        "workbench_path": str(workbench),
        "target_branch": target,
        "current_source_branch": current,
        "branch_matches": current == target,
        "agent_branch": agent,
        "source_dirty": source_dirty,
        "warnings": warnings,
        **shown,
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
    data = _describe_handoff(workbench, source_repo, meta, with_diff=True)
    diff = data["diff"]
    truncated = len(diff) > MAX_DIFF_CHARS
    if truncated:
        diff = diff[:MAX_DIFF_CHARS] + "\n\n[...diff truncated...]"
    return {**data, "workbench_dirty": git_dirty(workbench), "diff": diff, "diff_truncated": truncated}
