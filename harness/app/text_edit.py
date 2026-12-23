import os
import tempfile
from pathlib import Path


class EditError(ValueError):
    pass


def replace_in_text(text: str, old: str, new: str, replace_all: bool = False) -> tuple[str, int]:
    if not old:
        raise EditError("old_text can't be empty. Use the write tool to create a file")
    if old == new:
        raise EditError("old_text and new_text are the same, so nothing would change")
    count = text.count(old)
    if not count and "\r\n" in text:
        old, new = (part.replace("\r\n", "\n").replace("\n", "\r\n") for part in (old, new))
        count = text.count(old)
    if not count:
        raise EditError(
            "old_text wasn't found. It must match the file exactly, including spaces and line breaks. Read the file again and copy the text from it"
        )
    if count > 1 and not replace_all:
        raise EditError(f"old_text appears {count} times. Add surrounding lines so it matches one place, or set replace_all to true")
    return text.replace(old, new), count


def replace_in_file(path: Path, old: str, new: str, replace_all: bool = False) -> int:
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as exc:
        raise EditError("This isn't a UTF-8 text file, so it can't be edited") from exc
    updated, count = replace_in_text(text, old, new, replace_all)
    fd, tmp = tempfile.mkstemp(prefix="tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(updated.encode("utf-8"))
        os.chmod(tmp, path.stat().st_mode & 0o777)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return count
