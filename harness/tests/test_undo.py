import asyncio
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HARNESS_DIR = Path(__file__).resolve().parents[1]
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from fastapi.testclient import TestClient

from app import database as db
from app import harness_settings, main, tools, trash


class UndoDeleteTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.db_path = self.root / "harness.db"
        self.held = self.root / "undo"
        for target, name, value in (
            (db, "DB_PATH", self.db_path),
            (db, "DATA_DIR", self.root),
            (db, "WORKSPACE_DIR", self.workspace),
            (tools, "WORKSPACE_DIR", self.workspace),
            (trash, "TRASH_DIR", self.held),
            (main.compare, "recover", lambda: None),
            (main, "ensure_api_key", lambda: ""),
        ):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        client = TestClient(main.app, base_url="http://127.0.0.1")
        self.client = client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)

    def rows(self) -> dict[str, list[tuple]]:
        con = sqlite3.connect(self.db_path)
        try:
            return {t: con.execute(f"SELECT * FROM {t}").fetchall() for t, _ in db._CONVERSATION_TABLES}
        finally:
            con.close()

    def undo(self, token: str):
        return self.client.post(f"/api/undo/{token}", json={})

    def test_chat_comes_back_exactly_as_it_was(self) -> None:
        async def fill() -> str:
            conv = await db.create_conversation(title="Trip")
            other = await db.create_conversation(title="Other")
            await db.add_message(conv["id"], "user", "hi", attachments=[{"name": "a.txt"}])
            reply = await db.add_message(conv["id"], "assistant", "hello", thinking="hm", continuation={"reason": "length"})
            await db.add_message(other["id"], "user", "stay")
            await db.save_compaction(
                conv["id"],
                summary_markdown="sum",
                sections=[],
                discarded=[],
                covered_message_ids=[reply["id"]],
                tokens_before=10,
                tokens_after=5,
            )
            await harness_settings.propose(conv["id"], {"temperature": 0.4}, source="user")
            return conv["id"]

        conv_id = asyncio.run(fill())
        before = self.rows()
        self.assertTrue(all(before.values()))
        token = self.client.delete(f"/api/conversations/{conv_id}").json()["undo"]
        self.assertEqual(self.client.get(f"/api/conversations/{conv_id}").status_code, 404)
        self.assertEqual([len(r) for r in self.rows().values()], [1, 1, 0, 0])
        self.assertEqual(self.undo(token).status_code, 200)
        self.assertEqual({t: sorted(r) for t, r in self.rows().items()}, {t: sorted(r) for t, r in before.items()})
        self.assertEqual(self.undo(token).status_code, 409)

    def test_unknown_chat_and_token(self) -> None:
        self.assertEqual(self.client.delete("/api/conversations/nope").status_code, 404)
        self.assertEqual(self.undo("nope").json()["detail"], "Too late to undo")

    def test_file_comes_back_even_when_its_folder_is_gone(self) -> None:
        path = self.workspace / "out" / "a b.bin"
        path.parent.mkdir()
        path.write_bytes(b"\x00\xff")
        token = self.client.delete("/api/workspace/files/out/a b.bin").json()["undo"]
        self.assertEqual(self.client.get("/api/workspace/files").json()["files"], [])
        path.parent.rmdir()
        self.assertEqual(self.undo(token).status_code, 200)
        self.assertEqual(path.read_bytes(), b"\x00\xff")
        self.assertEqual(list(self.held.iterdir()), [])

    def test_file_undo_never_overwrites_a_newer_file(self) -> None:
        path = self.workspace / "a.txt"
        path.write_text("old")
        token = self.client.delete("/api/workspace/files/a.txt").json()["undo"]
        path.write_text("new")
        self.assertEqual(self.undo(token).status_code, 409)
        self.assertEqual(path.read_text(), "new")
        path.unlink()
        self.assertEqual(self.undo(token).status_code, 200)
        self.assertEqual(path.read_text(), "old")

    def test_file_undo_stays_inside_the_workspace(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        (self.workspace / "d").mkdir()
        (self.workspace / "d" / "a.txt").write_text("x")
        token = self.client.delete("/api/workspace/files/d/a.txt").json()["undo"]
        (self.workspace / "d").rmdir()
        (self.workspace / "d").symlink_to(outside)
        self.assertGreaterEqual(self.undo(token).status_code, 400)
        self.assertEqual(list(outside.iterdir()), [])

    def test_expired_deletes_are_gone_for_good(self) -> None:
        (self.workspace / "a.txt").write_text("x")
        with mock.patch.object(trash, "KEEP_SECONDS", 0.0):
            token = self.client.delete("/api/workspace/files/a.txt").json()["undo"]
        self.client.get("/api/workspace/files")
        self.assertEqual(self.undo(token).status_code, 409)
        self.assertEqual(list(self.held.iterdir()), [])

    def test_clear_removes_leftovers(self) -> None:
        self.held.mkdir(exist_ok=True)
        (self.held / "left").write_text("x")
        trash.clear()
        self.assertFalse(self.held.exists())

    def test_deleted_preset_comes_back_as_the_default(self) -> None:
        params = {**harness_settings.preset_params(harness_settings.PRESETS["fast"]), "system_prompt": "x"}
        self.client.post("/api/presets", json={"name": "Calm", "params": params})
        asyncio.run(db.set_app_setting("default_preset", "custom-calm"))
        data = self.client.delete("/api/presets/custom-calm").json()
        self.assertNotIn("custom-calm", [p["id"] for p in data["presets"]])
        back = self.client.post(f"/api/settings/changes/{data['change_id']}/undo").json()
        self.assertIn("custom-calm", [p["id"] for p in back["presets"]])
        self.assertEqual(back["harness_settings"]["default_preset"], "custom-calm")


if __name__ == "__main__":
    unittest.main()
