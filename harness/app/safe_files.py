import errno
import os
import secrets
import stat
from pathlib import Path

from .config import OWN_FILE_PREFIX

_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE = os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


class UnsafePathError(PermissionError):
    pass


def _open_folder(root: Path, path: Path, create: bool) -> int:
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for name in path.relative_to(root).parts[:-1]:
            if create:
                try:
                    os.mkdir(name, dir_fd=fd)
                except FileExistsError:
                    pass
            inner = os.open(name, _FOLDER, dir_fd=fd)
            os.close(fd)
            fd = inner
        return fd
    except OSError as exc:
        os.close(fd)
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise UnsafePathError(f"'{path.name}' can't be opened: a folder in its path is a link or not a folder.") from exc
        raise


def _open_file(folder: int, path: Path, flags: int) -> int:
    refused = UnsafePathError(f"'{path.name}' is a link or not a regular file, so it can't be used.")
    try:
        fd = os.open(path.name, flags | _FILE, 0o666, dir_fd=folder)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENXIO, errno.EISDIR):
            raise refused from exc
        raise
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise refused
    return fd


def read_bytes(root: Path, path: Path, limit: int) -> tuple[bytes, int]:
    folder = _open_folder(root, path, create=False)
    try:
        fd = _open_file(folder, path, os.O_RDONLY)
    finally:
        os.close(folder)
    with os.fdopen(fd, "rb") as fh:
        return fh.read(limit), os.fstat(fd).st_size


def write_bytes(root: Path, path: Path, data: bytes, only_new: bool = False) -> None:
    folder = _open_folder(root, path, create=True)
    try:
        fd = _open_file(folder, path, os.O_WRONLY | os.O_CREAT | (os.O_EXCL if only_new else 0))
    finally:
        os.close(folder)
    with os.fdopen(fd, "wb") as fh:
        fh.truncate(0)
        fh.write(data)


def replace_bytes(root: Path, path: Path, old: bytes, new: bytes) -> None:
    folder = _open_folder(root, path, create=False)
    tmp = f"{OWN_FILE_PREFIX}{secrets.token_hex(8)}"
    try:
        with os.fdopen(_open_file(folder, path, os.O_RDONLY), "rb") as fh:
            if fh.read(len(old) + 1) != old:
                raise ValueError("The file changed while it was being edited. Read it again")
            mode = stat.S_IMODE(os.fstat(fh.fileno()).st_mode) & 0o777
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _FILE, 0o600, dir_fd=folder)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(new)
                os.fchmod(fd, mode)
            os.replace(tmp, path.name, src_dir_fd=folder, dst_dir_fd=folder)
        except BaseException:
            os.unlink(tmp, dir_fd=folder)
            raise
    finally:
        os.close(folder)
