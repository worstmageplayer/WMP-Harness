import re
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, NamedTuple

from .common import SandboxError, meta_dir, resolved
from .git import common_git_dir, git_run

COMMIT_ID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
REVIEW_REF = "refs/heads/proposed"


class ImportFailed(SandboxError):
    pass


class Review(NamedTuple):
    folder: Path
    source_repo: Path
    base: str
    commit: str

    def git(self, *args: str, clip: int | None = None) -> str:
        res = git_run(self.folder, *args, source_repo=self.source_repo, timeout=120.0, clip=clip)
        if res.returncode != 0:
            raise SandboxError(f"The changes couldn't be read: {res.stderr.strip()}")
        return res.stdout


def branch_commit(workbench: Path, branch: str) -> str:
    res = git_run(workbench, "rev-parse", "--verify", f"refs/heads/{branch}^{{commit}}")
    commit = res.stdout.strip()
    if res.returncode != 0 or not COMMIT_ID.fullmatch(commit):
        raise ImportFailed(res.stderr.strip() or "the branch does not exist.")
    return commit


def has_commit(repo: Path, commit: str) -> bool:
    return git_run(repo, "cat-file", "-e", f"{commit}^{{commit}}").returncode == 0


def fetch_target(workbench: Path, source_repo: Path, target_branch: str) -> None:
    git_run(workbench, "remote", "set-url", "origin", str(source_repo))
    git_run(workbench, "fetch", "origin", target_branch, source_repo=source_repo)


@contextmanager
def branch_bundle(workbench: Path, branch: str, target_branch: str) -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="bundle-", dir=meta_dir()) as tmp_dir:
        bundle = resolved(tmp_dir) / "branch.bundle"
        revisions = (f"refs/heads/{branch}", f"^refs/remotes/origin/{target_branch}")
        with bundle.open("wb") as fh:
            created = git_run(workbench, "bundle", "create", "-", *revisions, timeout=300.0, stdout=fh)
        if created.returncode != 0:
            raise ImportFailed(created.stderr.strip() or "git bundle failed.")
        yield bundle


def _target_commit(source_repo: Path, target_branch: str) -> str:
    res = git_run(source_repo, "rev-parse", "--verify", f"refs/heads/{target_branch}^{{commit}}")
    if res.returncode != 0:
        raise SandboxError(f"Branch '{target_branch}' no longer exists in '{source_repo}'.")
    return res.stdout.strip()


def _borrow_history(folder: Path, source_repo: Path) -> None:
    common = common_git_dir(source_repo)
    if common is None:
        raise SandboxError(f"'{source_repo}' isn't a readable git repository.")
    (folder / ".git" / "objects" / "info" / "alternates").write_text(f"{common / 'objects'}\n", encoding="utf-8")
    if (common / "shallow").is_file():
        (folder / ".git" / "shallow").write_bytes((common / "shallow").read_bytes())


@contextmanager
def open_review(workbench: Path, source_repo: Path, branch: str, target_branch: str) -> Iterator[Review]:
    base = _target_commit(source_repo, target_branch)
    commit = branch_commit(workbench, branch)
    with tempfile.TemporaryDirectory(prefix="review-", dir=meta_dir()) as tmp_dir:
        folder = resolved(tmp_dir)
        review = Review(folder, source_repo, base, commit)
        git_run(folder, "init", "--quiet", "--template=")
        (folder / ".git" / "objects" / "info").mkdir(exist_ok=True)
        _borrow_history(folder, source_repo)
        if has_commit(source_repo, commit):
            review.git("update-ref", REVIEW_REF, commit)
        else:
            with branch_bundle(workbench, branch, target_branch) as bundle:
                (folder / "branch.bundle").write_bytes(bundle.read_bytes())
            review.git("fetch", "--quiet", "--no-tags", "branch.bundle", f"refs/heads/{branch}:{REVIEW_REF}")
        if review.git("rev-parse", REVIEW_REF).strip() != commit:
            raise SandboxError("The branch changed while it was being read. Open the review again.")
        yield review
