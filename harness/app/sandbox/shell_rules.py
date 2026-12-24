import shlex
from pathlib import Path

from .common import SandboxCommandError, is_within, resolved, workbench_dir

SEPARATORS = (";", "&", "&&", "|", "||", "\n")
SHELLS = ("sh", "bash", "zsh", "dash")
SHELL_COMMAND_FLAGS = ("-c", "-lc", "-ic")
PRIVILEGE_COMMANDS = ("sudo", "su", "doas", "pkexec")
CHANGING_COMMANDS = ("rm", "chmod", "chown", "mv")
GIT_PATH_OPTIONS = ("-C", "--git-dir", "--work-tree")
GIT_VALUE_OPTIONS = ("-c", "--config-env")
GIT_REMOTE_CHANGES = ("add", "set-url", "remove", "rm", "rename")
GIT_BLOCKED = {
    "push": "never push from the sandbox. Commit in the workbench and call sandbox_handoff.",
    "rebase": "never rewrite history. Use 'git merge --no-edit' to integrate upstream changes.",
    "filter-branch": "history rewriting is forbidden in the Proposal Sandbox.",
    "filter-repo": "history rewriting is forbidden in the Proposal Sandbox.",
}


def _split_segments(command: str) -> list[list[str]]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|\n")
    lexer.whitespace_split = True
    segments: list[list[str]] = [[]]
    for token in lexer:
        if token in SEPARATORS:
            segments.append([])
        else:
            segments[-1].append(token)
    return [segment for segment in segments if segment]


def _without_assignments(segment: list[str]) -> list[str]:
    start = 0
    while start < len(segment) and "=" in segment[start] and not segment[start].startswith("-"):
        start += 1
    return segment[start:]


def _is_outside(arg: str, repo: Path | None, allow_tmp: bool = False) -> bool:
    path = arg.strip()
    if not path:
        return False
    if path in ("/", "/*", "~") or path.startswith(("~/", "$HOME", "${HOME}")):
        return True
    if allow_tmp and (path == "/tmp" or path.startswith("/tmp/")):
        return False
    base = resolved(repo or workbench_dir())
    return not is_within(resolved(base / path), base)


def _copy_destination(args: list[str]) -> str | None:
    plain: list[str] = []
    for i, arg in enumerate(args):
        if arg in ("-t", "--target-directory") and i + 1 < len(args):
            return args[i + 1]
        if arg.startswith("--target-directory="):
            return arg.split("=", 1)[1]
        if not arg.startswith("-"):
            plain.append(arg)
    return plain[-1] if len(plain) >= 2 else None


def _git_path_option(args: list[str]) -> tuple[str, str, int] | None:
    for option in GIT_PATH_OPTIONS:
        if args[0] == option and len(args) > 1:
            return f"{option} {args[1]}", args[1], 2
        joined = option if option == "-C" else f"{option}="
        if args[0].startswith(joined) and args[0] != option:
            return args[0], args[0].removeprefix(joined), 1
    return None


def _check_git(args: list[str], repo: Path | None) -> None:
    while args and args[0].startswith("-"):
        option = _git_path_option(args)
        if option is None:
            args = args[2 if args[0] in GIT_VALUE_OPTIONS else 1 :]
            continue
        shown, path, width = option
        if _is_outside(path, repo):
            why = (
                ": git commands may only run inside the workbench directory."
                if shown.startswith("-C")
                else " targeting outside the workbench."
            )
            raise SandboxCommandError(f"Blocked 'git {shown}'{why}")
        args = args[width:]

    subcommand = args[0] if args else ""
    if subcommand in GIT_BLOCKED:
        raise SandboxCommandError(f"Blocked 'git {subcommand}': {GIT_BLOCKED[subcommand]}")
    if subcommand == "remote" and args[1:2] and args[1] in GIT_REMOTE_CHANGES:
        raise SandboxCommandError(
            f"Blocked 'git remote {args[1]}': modifying git remotes inside the sandbox is forbidden."
        )


def _check_program(program: str, args: list[str], repo: Path | None) -> None:
    if program in SHELLS:
        for flag, script in zip(args, args[1:]):
            if flag in SHELL_COMMAND_FLAGS:
                validate_shell_command(script, workbench_repo_dir=repo)
    elif program in PRIVILEGE_COMMANDS:
        raise SandboxCommandError(
            f"Blocked privilege escalation command '{program}'. Run normal build/test commands inside the workbench."
        )
    elif program == "git":
        _check_git(args, repo)
    elif program in CHANGING_COMMANDS:
        for arg in args:
            if not arg.startswith("-") and _is_outside(arg, repo, allow_tmp=True):
                raise SandboxCommandError(
                    f"Blocked '{program}' targeting path '{arg}' outside the workbench. "
                    "File modifications are restricted to the workbench directory."
                )
    elif program == "cp":
        destination = _copy_destination(args)
        if destination and _is_outside(destination, repo, allow_tmp=True):
            raise SandboxCommandError(f"Blocked 'cp' destination '{destination}' outside the workbench.")


def validate_shell_command(cmd: str, workbench_repo_dir: Path | None = None) -> None:
    raw = str(cmd or "").strip()
    if not raw:
        raise SandboxCommandError("Command cannot be empty.")
    try:
        segments = _split_segments(raw)
    except ValueError as exc:
        raise SandboxCommandError(f"Invalid shell syntax: {exc}")
    for segment in segments:
        command = _without_assignments(segment)
        if command:
            _check_program(Path(command[0]).name, command[1:], workbench_repo_dir)
