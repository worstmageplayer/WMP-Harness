import asyncio
import io
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

HARNESS_DIR = Path(__file__).resolve().parents[1]
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

import httpx
from fastapi.testclient import TestClient

from app import database as db
from app import agent, config, file_extract, tools
from app.main import app
from app.routes import workspace


def _make_pdf(pages: list[str]) -> bytes:
    objects: list[bytes] = []

    def add_obj(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog_id = add_obj(b"")
    pages_id = add_obj(b"")
    font_id = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    page_ids: list[int] = []
    for text in pages:
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET\n".encode("latin-1") if text else b""
        content_id = add_obj(
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii")
            + stream
            + b"endstream"
        )
        page_id = add_obj(
            f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {content_id} 0 R >>".encode("ascii")
        )
        page_ids.append(page_id)

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[pages_id - 1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")
    objects[catalog_id - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode("ascii")

    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n")
    offsets = [0]
    for idx, body in enumerate(objects, start=1):
        offsets.append(buf.tell())
        buf.write(f"{idx} 0 obj\n".encode("ascii"))
        buf.write(body)
        buf.write(b"\nendobj\n")

    xref_pos = buf.tell()
    buf.write(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    buf.write(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.write(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\n"
        f"startxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return buf.getvalue()


def _make_docx(paragraphs: list[str]) -> bytes:
    body = "".join(
        f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    ).encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", xml)
    return buf.getvalue()


def _make_odt(paragraphs: list[str]) -> bytes:
    body = "".join(f"<text:p>{p}</text:p>" for p in paragraphs)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-content '
        'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
        f"<office:body><office:text>{body}</office:text></office:body>"
        "</office:document-content>"
    ).encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("content.xml", xml)
    return buf.getvalue()


class FileExtractTests(unittest.TestCase):
    def test_extracts_multipage_pdf(self):
        pdf_bytes = _make_pdf(["Hello from page one", "Second page content"])
        res = file_extract.extract_text_from_bytes("report.pdf", pdf_bytes)
        self.assertEqual(res["name"], "report.pdf")
        self.assertEqual(res["kind"], "pdf")
        self.assertEqual(res["pages"], 2)
        self.assertFalse(res["truncated"])
        self.assertIn("--- Page 1 ---", res["content"])
        self.assertIn("Hello from page one", res["content"])
        self.assertIn("--- Page 2 ---", res["content"])
        self.assertIn("Second page content", res["content"])

    def test_rejects_blank_scanned_pdf(self):
        pdf_bytes = _make_pdf([""])
        with self.assertRaisesRegex(ValueError, "No extractable text"):
            file_extract.extract_text_from_bytes("scan.pdf", pdf_bytes)

    def test_extracts_docx_and_odt(self):
        docx = file_extract.extract_text_from_bytes("notes.docx", _make_docx(["Alpha", "Beta"]))
        self.assertEqual(docx["kind"], "docx")
        self.assertEqual(docx["content"], "Alpha\n\nBeta")

        odt = file_extract.extract_text_from_bytes("notes.odt", _make_odt(["Gamma", "Delta"]))
        self.assertEqual(odt["kind"], "odt")
        self.assertEqual(odt["content"], "Gamma\n\nDelta")

    def test_damaged_documents_are_refused(self):
        whole = _make_docx(["Alpha"])
        broken_xml = io.BytesIO()
        with zipfile.ZipFile(broken_xml, "w") as zf:
            zf.writestr("word/document.xml", "<w:document")
        for name, data in (("a.docx", whole[:60]), ("a.docx", broken_xml.getvalue()), ("a.odt", whole), ("a.odt", b"nothing")):
            with self.subTest(name), self.assertRaisesRegex(ValueError, "Could not read"):
                file_extract.extract_text_from_bytes(name, data)

    def test_a_slow_pdf_is_refused(self):
        slow = mock.Mock(side_effect=subprocess.TimeoutExpired("pdftotext", 60))
        with mock.patch.object(file_extract.shutil, "which", lambda _: "/usr/bin/pdftotext"), mock.patch.object(file_extract, "run_capped", slow):
            with self.assertRaisesRegex(ValueError, "longer than a minute"):
                file_extract.extract_text_from_bytes("a.pdf", _make_pdf(["x"]))

    def test_utf16_text(self):
        for encoding in ("utf-16", "utf-16-be"):
            data = (b"\xfe\xff" if encoding == "utf-16-be" else b"") + "café 日本".encode(encoding)
            self.assertEqual(file_extract.extract_text_from_bytes("a.txt", data)["content"], "café 日本")

    def test_rtf_becomes_plain_text(self):
        rtf = (
            rb"{\rtf1\ansi\ansicpg1252{\fonttbl{\f0 Times;}}{\*\generator Word;}\uc1\pard Hello \b bold\b0  text\par "
            rb"Caf\'e9 \u8364?5 \{x\}\par}"
        )
        res = file_extract.extract_text_from_bytes("a.rtf", rtf)
        self.assertEqual((res["kind"], res["content"]), ("rtf", "Hello bold text\nCaf\u00e9 \u20ac5 {x}"))

    def test_rejects_unsupported_binary(self):
        with self.assertRaisesRegex(ValueError, "Unsupported file type"):
            file_extract.extract_text_from_bytes("photo.png", b"\x89PNG\r\n\x1a\n\x00\x00")
        with self.assertRaisesRegex(ValueError, "Unsupported binary"):
            file_extract.extract_text_from_bytes("blob.dat", b"abc\x00def")

    def test_truncates_oversized_text(self):
        res = file_extract.extract_text_from_bytes("big.txt", b"a" * 500, max_chars=100)
        self.assertTrue(res["truncated"])
        self.assertIn("truncated at 100 of 500 characters", res["content"])


class AttachmentEndpointTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        root = Path(self.tmpdir.name)
        self.db_path = root / "harness.db"
        self.ws_dir = root / "workspace"
        self.ws_dir.mkdir(parents=True, exist_ok=True)
        self.patches = [
            mock.patch.object(db, "DATA_DIR", root),
            mock.patch.object(db, "DB_PATH", self.db_path),
            mock.patch.object(db, "WORKSPACE_DIR", self.ws_dir),
            mock.patch.object(tools, "WORKSPACE_DIR", self.ws_dir),
        ]
        for p in self.patches:
            p.start()
        asyncio.run(db.init_db())
        self.client = TestClient(app, base_url="http://127.0.0.1")

    def tearDown(self):
        self.client.close()
        for p in self.patches:
            p.stop()
        self.tmpdir.cleanup()

    def test_extract_endpoint_accepts_pdf(self):
        pdf_bytes = _make_pdf(["Quarterly revenue summary"])
        resp = self.client.post(
            "/api/attachments/extract",
            files={"file": ("q4.pdf", pdf_bytes, "application/pdf")},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["name"], "q4.pdf")
        self.assertEqual(data["kind"], "pdf")
        self.assertEqual(data["pages"], 1)
        self.assertIn("Quarterly revenue summary", data["content"])

    def test_extract_endpoint_rejects_oversized_file(self):
        with mock.patch.object(workspace, "MAX_UPLOAD_BYTES", 64):
            resp = self.client.post(
                "/api/attachments/extract",
                files={"file": ("huge.txt", b"x" * 100, "text/plain")},
            )
        self.assertEqual(resp.status_code, 413)

    def test_uploads_never_replace_a_file(self):
        saved = [self.client.post("/api/workspace/upload", files={"file": ("tmp.tar.gz", body)}).json()["path"] for body in (b"1", b"2", b"3")]
        self.assertEqual(saved, ["tmp.tar.gz", "tmp.tar (2).gz", "tmp.tar (3).gz"])
        self.assertEqual((self.ws_dir / "tmp.tar.gz").read_bytes(), b"1")
        self.assertEqual(len(self.client.get("/api/workspace/files").json()["files"]), 3)

    def test_a_full_folder_lists_the_newest_files(self):
        for number in range(12):
            path = self.ws_dir / f"f{number:02}.txt"
            path.touch()
            os.utime(path, (number, number))
        (self.ws_dir / f"{config.OWN_FILE_PREFIX}x.py").touch()
        with mock.patch.object(tools, "MAX_LISTED_FILES", 10):
            listed = self.client.get("/api/workspace/files").json()
            text = asyncio.run(tools._tool_workspace_list())
        self.assertEqual(([f["path"] for f in listed["files"]], listed["total"]), ([f"f{n:02}.txt" for n in range(2, 12)], 12))
        self.assertIn("The newest 10 of 12 files are listed", text)

    def test_workspace_read_extracts_pdf(self):
        pdf_path = self.ws_dir / "manual.pdf"
        pdf_path.write_bytes(_make_pdf(["Safety instructions inside workspace"]))
        text = asyncio.run(tools._tool_workspace_read("manual.pdf"))
        self.assertIn("Safety instructions inside workspace", text)

    def test_chat_accepts_attachment_without_message_text(self):
        conv = asyncio.run(db.create_conversation())
        captured_messages = []

        async def fake_stream(messages, **kwargs):
            captured_messages.extend(messages)
            yield {"type": "content_delta", "text": "Summarized."}
            yield {
                "type": "completion_end",
                "content": "Summarized.",
                "thinking": "",
                "raw_content": "Summarized.",
                "raw_thinking": "",
                "finish_reason": "stop",
                "tool_calls": [],
                "metrics": {"completion_tokens": 2, "prompt_tokens": 10},
            }

        with mock.patch.object(agent, "stream_chat_completion", side_effect=fake_stream):
            resp = self.client.post(
                f"/api/conversations/{conv['id']}/chat",
                json={
                    "message": "",
                    "attachments": [
                        {"name": "paper.pdf", "content": "Key findings here.", "kind": "pdf", "pages": 3}
                    ],
                },
            )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(any("Key findings here." in str(m.get("content", "")) for m in captured_messages))
        updated = asyncio.run(db.get_conversation(conv["id"]))
        self.assertEqual(updated["title"], "paper.pdf")
        self.assertEqual(updated["messages"][0]["attachments"][0]["pages"], 3)


class FetchTests(unittest.TestCase):
    def fetch(self, body: bytes, content_type: str, path: str = "/page") -> str:
        answer = httpx.MockTransport(lambda _: httpx.Response(200, headers={"content-type": content_type}, content=body))
        real = tools.web_fetch.fetch

        async def resolve(host: str, port: int) -> list[str]:
            return ["93.184.215.14"]

        with (
            mock.patch.object(tools.web_fetch, "_resolve", resolve),
            mock.patch.object(tools.web_fetch, "fetch", lambda url, limit: real(url, limit, answer)),
        ):
            return asyncio.run(tools.execute_tool("fetch_url", {"url": f"https://example.com{path}"}))

    def test_pages_and_documents(self):
        page = "<html><body><nav>menu</nav><p>caf\u00e9</p></body></html>"
        for body, content_type, expected in (
            (page.encode(), "text/html; charset=utf-8", "caf\u00e9"),
            (page.replace("<body>", "<head><meta charset=latin-1></head><body>").encode("latin-1"), "text/html", "caf\u00e9"),
            ("caf\u00e9".encode("cp1252"), "text/plain; charset=cp1252", "caf\u00e9"),
            (b'{"a": 1}', "application/json", '{"a": 1}'),
            (_make_pdf(["Inside the file"]), "application/pdf", "Inside the file"),
            (b"", "text/plain", "(Page returned no readable text)"),
        ):
            with self.subTest(content_type):
                self.assertEqual(self.fetch(body, content_type), expected)
        self.assertIn("Unsupported file type", self.fetch(b"\x89PNG\0", "image/png", "/a.png"))

    def test_a_huge_page_is_cut(self):
        with mock.patch.object(tools, "MAX_PAGE_BYTES", 50_000):
            self.assertIn("truncated to 12,000", self.fetch(b"x" * 90_000, "text/plain"))
            self.assertIn("larger than", self.fetch(_make_pdf(["a"]) + b" " * 90_000, "application/pdf"))


class NumberTests(unittest.TestCase):
    def test_blank_numbers_use_the_default(self):
        self.assertEqual([tools._number(value, 5) for value in (None, "", "abc", "7", 3.0)], [5, 5, 5, 7, 3])


if __name__ == "__main__":
    unittest.main()
