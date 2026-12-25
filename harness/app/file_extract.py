import codecs
import io
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path
from typing import Any

from .capped import TooMuchOutput, run_capped

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_ATTACHMENT_CHARS = 200_000
MAX_UNPACKED_BYTES = 50_000_000

_BINARY_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".tiff", ".tif", ".avif", ".heic",
    ".mp3", ".wav", ".ogg", ".flac", ".aac", ".m4a",
    ".mp4", ".mkv", ".avi", ".mov", ".webm",
    ".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".rar",
    ".exe", ".dll", ".so", ".dylib", ".bin", ".o", ".a", ".pyc", ".wasm",
    ".gguf", ".safetensors", ".pt", ".pth", ".onnx",
    ".ttf", ".otf", ".woff", ".woff2",
    ".sqlite", ".db",
}


def format_attachment_block(
    name: str,
    content: str,
    *,
    max_chars: int = MAX_ATTACHMENT_CHARS,
) -> str:
    body = content or ""
    if len(body) > max_chars:
        body = (
            body[:max_chars]
            + f"\n\n[...truncated at {max_chars:,} of {len(content):,} characters...]"
        )
    return f"[Attached file: {name}]\n```\n{body}\n```"


def _extract_pdf_pdftotext(data: bytes) -> tuple[str, int]:
    pdftotext = shutil.which("pdftotext")
    if not pdftotext:
        raise FileNotFoundError("pdftotext is not installed")

    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=True) as tmp:
        tmp.write(data)
        tmp.flush()
        try:
            proc = run_capped(
                [pdftotext, "-enc", "UTF-8", tmp.name, "-"], limit=MAX_UNPACKED_BYTES, timeout=60.0, clip=True
            )
        except TooMuchOutput as exc:
            raise ValueError(f"Could not read PDF: {exc}") from exc
        except subprocess.TimeoutExpired as exc:
            raise ValueError("Could not read PDF: it took longer than a minute.") from exc

    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(f"Could not read PDF: {err or 'invalid or encrypted PDF'}")

    raw_text = proc.stdout.decode("utf-8", errors="replace")
    raw_pages = raw_text.split("\f")
    if raw_pages and not raw_pages[-1].strip():
        raw_pages.pop()
    page_count = max(1, len(raw_pages))

    if page_count == 1:
        text = raw_pages[0].strip() if raw_pages else ""
    else:
        parts = []
        for idx, page_text in enumerate(raw_pages, start=1):
            cleaned = page_text.strip()
            if cleaned:
                parts.append(f"--- Page {idx} ---\n{cleaned}")
        text = "\n\n".join(parts)

    return text, page_count


def _extract_pdf_pypdf(data: bytes) -> tuple[str, int]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError(
            "PDF extraction requires pdftotext (poppler-utils) or pypdf."
        ) from exc

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ValueError("PDF is password-protected and cannot be read.")
        page_count = len(reader.pages)
        if page_count <= 1:
            text = (reader.pages[0].extract_text() or "").strip() if page_count == 1 else ""
        else:
            parts = []
            length = 0
            for idx, page in enumerate(reader.pages, start=1):
                cleaned = (page.extract_text() or "").strip()
                if cleaned:
                    parts.append(f"--- Page {idx} ---\n{cleaned}")
                    length += len(cleaned)
                if length > MAX_UNPACKED_BYTES:
                    break
            text = "\n\n".join(parts)
        return text, page_count
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"Could not read PDF: {exc}") from exc


def _extract_pdf(data: bytes) -> tuple[str, int]:
    if shutil.which("pdftotext"):
        return _extract_pdf_pdftotext(data)
    return _extract_pdf_pypdf(data)


def _read_member(archive: zipfile.ZipFile, name: str) -> bytes:
    with archive.open(name) as fh:
        data = fh.read(MAX_UNPACKED_BYTES + 1)
    if len(data) > MAX_UNPACKED_BYTES:
        raise ValueError(f"The document's text is larger than {MAX_UNPACKED_BYTES // 1_000_000} MB.")
    return data


def _zipped_xml(data: bytes, part: str, kind: str) -> ET.Element:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            return ET.fromstring(_read_member(zf, part))
    except (zipfile.BadZipFile, KeyError, ET.ParseError, zlib.error, EOFError, NotImplementedError, RuntimeError) as exc:
        raise ValueError(f"Could not read {kind} file: it is damaged or protected.") from exc


def _extract_docx(data: bytes) -> str:
    root = _zipped_xml(data, "word/document.xml", "DOCX")
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    paragraphs: list[str] = []
    for p in root.iter(f"{ns}p"):
        runs = [t.text for t in p.iter(f"{ns}t") if t.text]
        line = "".join(runs).strip()
        if line:
            paragraphs.append(line)
    return "\n\n".join(paragraphs)


def _extract_odt(data: bytes) -> str:
    root = _zipped_xml(data, "content.xml", "ODT")
    text_ns = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
    paragraphs: list[str] = []
    for elem in root.iter():
        if elem.tag in (f"{text_ns}p", f"{text_ns}h"):
            line = "".join(elem.itertext()).strip()
            if line:
                paragraphs.append(line)
    return "\n\n".join(paragraphs)


_RTF_TOKEN = re.compile(r"\\([a-z]+)(-?\d+)? ?|\\'([0-9a-f]{2})|\\([^a-z])|([{}])|[\r\n]+|([^\\{}\r\n]+)", re.IGNORECASE)
_RTF_BREAKS = {"par": "\n", "line": "\n", "row": "\n", "sect": "\n\n", "page": "\n\n", "tab": "\t", "cell": "\t"}
_RTF_MARKS = {"emdash": "\u2014", "endash": "\u2013", "bullet": "\u2022", "lquote": "\u2018", "rquote": "\u2019", "ldblquote": "\u201c", "rdblquote": "\u201d"}
_RTF_HIDDEN = {"fonttbl", "colortbl", "stylesheet", "info", "pict", "object", "header", "footer", "listtable", "listoverridetable"}


def _rtf_codepage(source: str) -> str:
    found = re.search(r"\\ansicpg(\d+)", source)
    try:
        return codecs.lookup(f"cp{found[1]}").name if found else "cp1252"
    except LookupError:
        return "cp1252"


def _extract_rtf(data: bytes) -> str:
    source = data.decode("latin-1")
    codepage = _rtf_codepage(source)
    out: list[str] = []
    outer: list[tuple[bool, int]] = []
    hidden, fallback, skip = False, 1, 0
    for word, number, code, symbol, brace, text in _RTF_TOKEN.findall(source):
        word = word.lower()
        if brace == "{":
            outer.append((hidden, fallback))
        elif brace == "}":
            hidden, fallback = outer.pop() if outer else (False, 1)
            skip = 0
        elif symbol == "*" or word in _RTF_HIDDEN:
            hidden = True
        elif word == "uc":
            fallback = int(number or 1)
        elif hidden:
            continue
        elif word == "u" and number:
            out.append(chr(int(number) % 65536))
            skip = fallback
        elif word:
            out.append(_RTF_BREAKS.get(word) or _RTF_MARKS.get(word, ""))
        elif code and skip:
            skip -= 1
        elif code:
            out.append(bytes([int(code, 16)]).decode(codepage, errors="replace"))
        elif symbol:
            out.append({"~": " ", "_": "-", "-": ""}.get(symbol, symbol))
        elif text:
            out.append(text[skip:])
            skip = max(0, skip - len(text))
    joined = "".join(out).encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    return joined.strip()


def decode_bytes(data: bytes) -> str:
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def _decode_text(data: bytes, ext: str) -> str:
    text = decode_bytes(data)
    if "\x00" in text[:8192]:
        label = ext or "binary"
        raise ValueError(
            f"Unsupported binary file ({label}). Upload a PDF, DOCX, ODT, RTF, or text/code file."
        )
    return text


def extract_text_from_bytes(
    filename: str,
    data: bytes,
    *,
    max_chars: int = MAX_ATTACHMENT_CHARS,
) -> dict[str, Any]:
    clean_name = Path(filename or "file.txt").name.strip() or "file.txt"
    if not data:
        raise ValueError(f"'{clean_name}' is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        limit_mb = MAX_UPLOAD_BYTES // (1024 * 1024)
        raise ValueError(f"'{clean_name}' exceeds the {limit_mb} MB upload limit.")

    ext = Path(clean_name).suffix.lower()
    pages: int | None = None

    if ext == ".pdf" or data.startswith(b"%PDF-"):
        kind = "pdf"
        text, pages = _extract_pdf(data)
        if not text.strip():
            raise ValueError(
                f"No extractable text found in '{clean_name}' (it may be scanned or image-only)."
            )
    elif ext == ".docx":
        kind = "docx"
        text = _extract_docx(data)
        if not text.strip():
            raise ValueError(f"No readable text found in '{clean_name}'.")
    elif ext == ".odt":
        kind = "odt"
        text = _extract_odt(data)
        if not text.strip():
            raise ValueError(f"No readable text found in '{clean_name}'.")
    elif ext == ".rtf" or data.startswith(b"{\\rtf"):
        kind = "rtf"
        text = _extract_rtf(data)
        if not text:
            raise ValueError(f"No readable text found in '{clean_name}'.")
    elif ext in _BINARY_EXTS:
        raise ValueError(
            f"Unsupported file type ({ext}). Upload a PDF, DOCX, ODT, RTF, or text/code file."
        )
    else:
        kind = "text"
        text = _decode_text(data, ext)

    total_chars = len(text)
    truncated = total_chars > max_chars
    if truncated:
        text = (
            text[:max_chars]
            + f"\n\n[...truncated at {max_chars:,} of {total_chars:,} characters...]"
        )

    return {
        "name": clean_name,
        "content": text,
        "kind": kind,
        "size": len(data),
        "chars": len(text),
        "pages": pages,
        "truncated": truncated,
    }
