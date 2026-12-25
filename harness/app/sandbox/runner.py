import asyncio
import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

from .. import config
from .bwrap import bwrap_command, in_scope, refuse_if_not_started, with_limits
from .common import SandboxUnavailableError, resolved
from .git import ensure_own_files
from .meta import touch_meta
from .mounts import readonly_mount_args
from .output import MAX_OUTPUT_BYTES, CappedOutput
from .paths import validate_repo_name
from .policy import load_policy
from .shell_rules import validate_shell_command

MAX_SHELL_STDOUT = 16000
MAX_SHELL_STDERR = 6000
MAX_PYTHON_STDOUT = 10000
MAX_PYTHON_STDERR = 4000
WORKSPACE_DISK_MB = 4096
EXTRA_DISK_BYTES = 256 * 1024 * 1024
DISK_CHECK_SECONDS = 1.0


def build_python_bwrap_cmd(script_path: Path, workspace_dir: Path | None = None, timeout: int = 30) -> list[str]:
    folder = resolved(workspace_dir or config.WORKSPACE_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    python = "/usr/bin/python3" if Path("/usr/bin/python3").exists() else shutil.which("python3")
    if not python:
        raise SandboxUnavailableError("System python3 interpreter not found at /usr/bin/python3.")
    return bwrap_command(
        with_limits([python, str(resolved(script_path))], cpu_seconds=max(5, int(timeout)), file_bytes=64 * 1024 * 1024),
        mounts=["--bind", str(folder), str(folder)],
        env={"PATH": "/usr/bin:/bin", "HOME": str(folder), "PYTHONUNBUFFERED": "1"},
        cwd=folder,
    )


def build_shell_bwrap_cmd(
    workbench_repo_dir: Path,
    command: str,
    timeout: int = 60,
    allowed_dirs: list[str] | None = None,
) -> list[str]:
    repo = resolved(workbench_repo_dir)
    if not repo.is_dir():
        raise FileNotFoundError(f"Workbench repository directory does not exist: {repo}")
    if allowed_dirs is None:
        allowed_dirs = load_policy()["allowed_dirs"]
    shell = "/bin/bash" if Path("/bin/bash").exists() or Path("/usr/bin/bash").exists() else "/bin/sh"
    return bwrap_command(
        with_limits(
            [shell, "-c", command], cpu_seconds=max(5, min(int(timeout), 90)), file_bytes=256 * 1024 * 1024
        ),
        mounts=[*readonly_mount_args([Path(d) for d in allowed_dirs]), "--bind", str(repo), str(repo)],
        env={"PATH": "/usr/bin:/bin", "HOME": str(repo), "GIT_TERMINAL_PROMPT": "0"},
        cwd=repo,
    )


def folder_bytes(folder: Path) -> int:
    total = 0
    for dirpath, _, filenames in os.walk(folder, followlinks=False):
        for name in filenames:
            try:
                total += os.lstat(os.path.join(dirpath, name)).st_blocks * 512
            except OSError:
                pass
    return total


async def _stop_when_full(proc: asyncio.subprocess.Process, folder: Path, limit_mb: int) -> bool:
    start = await asyncio.to_thread(folder_bytes, folder)
    limit = max(start, limit_mb * 1024 * 1024) + EXTRA_DISK_BYTES
    pause = DISK_CHECK_SECONDS
    while proc.returncode is None:
        await asyncio.sleep(pause)
        began = time.monotonic()
        if await asyncio.to_thread(folder_bytes, folder) > limit:
            proc.kill()
            return True
        pause = max(DISK_CHECK_SECONDS, 5 * (time.monotonic() - began))
    return False


async def _run(
    cmd: list[str], cwd: Path, timeout: float, time_limit: int, limits: tuple[int, int], disk_mb: int
) -> dict[str, Any]:
    cmd, env = await asyncio.to_thread(in_scope, cmd)
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(cwd),
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    disk = asyncio.create_task(_stop_when_full(proc, cwd, disk_mb))
    stdout, stderr = CappedOutput(limits[0]), CappedOutput(limits[1])

    async def finish() -> None:
        await asyncio.gather(stdout.read(proc.stdout, proc), stderr.read(proc.stderr, proc))
        await proc.wait()

    stopped = ""
    try:
        await asyncio.wait_for(finish(), timeout)
    except TimeoutError:
        stopped = f"Timed out after {time_limit} seconds. This is what it printed until then."
    finally:
        if proc.returncode is None:
            proc.kill()
            await finish()
        filled = disk.done() and not disk.cancelled() and disk.exception() is None and disk.result()
        disk.cancel()

    if filled:
        raise OSError("The command was stopped because it wrote too much to the disk. Delete what isn't needed.")
    if stdout.flooded or stderr.flooded:
        stopped = f"Stopped because it printed more than {MAX_OUTPUT_BYTES // 1024**2} MB."
    if not stopped:
        refuse_if_not_started(int(proc.returncode or 0), stderr.text(""))
    note = "" if stopped else " The program ran in full."
    return {
        **({"stopped": stopped} if stopped else {}),
        "exit_code": None if stopped else int(proc.returncode or 0),
        "stdout": stdout.text(note),
        "stderr": stderr.text(note),
    }


async def run_python_sandboxed(
    code: str,
    workspace_dir: Path | None = None,
    timeout: int = 30,
) -> dict[str, Any]:
    ws_dir = resolved(workspace_dir or config.WORKSPACE_DIR)
    ws_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.NamedTemporaryFile(
        mode="w",
        prefix=config.OWN_FILE_PREFIX,
        suffix=".py",
        dir=ws_dir,
        delete=False,
        encoding="utf-8",
    ) as tmp:
        tmp.write(code)
        script_path = Path(tmp.name)

    try:
        cmd = build_python_bwrap_cmd(script_path, workspace_dir=ws_dir, timeout=timeout)
        return await _run(
            cmd, ws_dir, float(timeout), timeout, (MAX_PYTHON_STDOUT, MAX_PYTHON_STDERR), WORKSPACE_DISK_MB
        )
    finally:
        try:
            script_path.unlink(missing_ok=True)
        except OSError:
            pass


async def sandbox_shell(repo_name: str, command: str, timeout: int = 60) -> dict[str, Any]:
    wb_repo = validate_repo_name(repo_name)
    if not wb_repo.is_dir():
        raise FileNotFoundError(
            f"Workbench '{repo_name}' does not exist. Run sandbox_setup first."
        )

    clamped_timeout = max(5, min(int(timeout or 60), 90))
    validate_shell_command(command, workbench_repo_dir=wb_repo)
    await asyncio.to_thread(ensure_own_files, wb_repo)
    cmd = build_shell_bwrap_cmd(wb_repo, command, timeout=clamped_timeout)

    result = await _run(
        cmd,
        wb_repo,
        float(clamped_timeout + 2),
        clamped_timeout,
        (MAX_SHELL_STDOUT, MAX_SHELL_STDERR),
        load_policy()["max_workbench_mb"],
    )
    touch_meta(wb_repo.name)
    return {"repo_name": wb_repo.name, "cwd": str(wb_repo), **result}
