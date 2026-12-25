import io
import shutil
import tempfile
import xml.etree.ElementTree as ET
import zipfile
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


def _extract_docx(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            if "word/document.xml" not in zf.namelist():
                raise ValueError("Invalid DOCX file: missing word/document.xml.")
            xml_bytes = _read_member(zf, "word/document.xml")
    except zipfile.BadZipFile as exc:
        raise ValueError("Could not read DOCX file: invalid archive.") from exc

    root = ET.fromstring(xml_bytes)
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    paragraphs: list[str] = []
    for p in root.iter(f"{ns}p"):
        runs = [t.text for t in p.iter(f"{ns}t") if t.text]
        line = "".join(runs).strip()
        if line:
            paragraphs.append(line)
    return "\n\n".join(paragraphs)


def _extract_odt(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            if "content.xml" not in zf.namelist():
                raise ValueError("Invalid ODT file: missing content.xml.")
            xml_bytes = _read_member(zf, "content.xml")
    except zipfile.BadZipFile as exc:
        raise ValueError("Could not read ODT file: invalid archive.") from exc

    root = ET.fromstring(xml_bytes)
    text_ns = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
    paragraphs: list[str] = []
    for elem in root.iter():
        if elem.tag in (f"{text_ns}p", f"{text_ns}h"):
            line = "".join(elem.itertext()).strip()
            if line:
                paragraphs.append(line)
    return "\n\n".join(paragraphs)


def _decode_text(data: bytes, ext: str) -> str:
    if b"\x00" in data[:8192]:
        label = ext or "binary"
        raise ValueError(
            f"Unsupported binary file ({label}). Upload a PDF, DOCX, ODT, or text/code file."
        )
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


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
    elif ext in _BINARY_EXTS:
        raise ValueError(
            f"Unsupported file type ({ext}). Upload a PDF, DOCX, ODT, or text/code file."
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
