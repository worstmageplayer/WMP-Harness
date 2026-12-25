import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HARNESS_DIR = Path(__file__).resolve().parents[1]
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from app import database as db
from app import harness_settings as hs
from app.tools import execute_tool


class SettingsToolTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="wmp_settings_")
        tmp = Path(self._tmp.name)
        self._patches = [
            mock.patch.object(db, "DB_PATH", tmp / "harness.db"),
            mock.patch.object(db, "DATA_DIR", tmp),
            mock.patch.object(db, "WORKSPACE_DIR", tmp / "workspace"),
            mock.patch.object(hs, "read_env_settings", lambda: {"IDLE_STOP_MINUTES": 0}),
            mock.patch.object(hs, "write_env_settings", mock.Mock()),
            mock.patch.object(hs.sandbox, "load_policy", lambda: {"allowed_dirs": []}),
        ]
        for p in self._patches:
            p.start()
        self.run_async(db.init_db())
        self.conv_id = self.run_async(db.create_conversation())["id"]

    def tearDown(self) -> None:
        for p in self._patches:
            p.stop()
        self._tmp.cleanup()

    def run_async(self, coro):
        return asyncio.run(coro)

    def call(self, name: str, args: dict, **ctx) -> dict:
        context = {"conv_id": self.conv_id, **ctx}
        out = self.run_async(execute_tool(name, args, context))
        try:
            return json.loads(out)
        except json.JSONDecodeError:
            return {"text": out}

    def params(self) -> dict:
        return self.run_async(db.get_conversation(self.conv_id))["params"] or {}

    def test_chat_change_applies_now_and_reports_old_and_new(self) -> None:
        res = self.call("change_settings", {"changes": {"temperature": 0.3, "tools.web_search": "off"}})
        self.assertEqual(res["status"], "applied")
        self.assertIn("Temperature: 1 -> 0.3", res["items"])
        self.assertEqual(self.params()["temperature"], 0.3)
        self.assertNotIn("web_search", self.params()["enabled_tools"])

    def test_out_of_range_and_unknown_names_are_rejected(self) -> None:
        res = self.call("change_settings", {"changes": {"top_k": 999, "ctx_size": 1000000}})
        self.assertFalse(res["settings_card"])
        self.assertEqual(len(res["errors"]), 2)

    def test_harness_change_waits_for_apply(self) -> None:
        res = self.call("change_settings", {"changes": {"auto_titles": False}})
        self.assertEqual(res["status"], "pending")
        self.assertTrue(self.run_async(db.get_app_setting("auto_titles", True)))
        self.run_async(hs.apply(res["change_id"]))
        self.assertFalse(self.run_async(db.get_app_setting("auto_titles", True)))

    def test_any_change_after_untrusted_tool_waits_for_apply(self) -> None:
        res = self.call("change_settings", {"changes": {"temperature": 0.2}}, untrusted_input=True)
        self.assertEqual(res["status"], "pending")

    def test_undo_restores_only_changed_keys(self) -> None:
        res = self.call("change_settings", {"changes": {"temperature": 0.3}})
        self.run_async(db.update_conversation(self.conv_id, params={**self.params(), "top_p": 0.5}))
        self.run_async(hs.undo(res["change_id"]))
        self.assertEqual(self.params()["temperature"], 1.0)
        self.assertEqual(self.params()["top_p"], 0.5)

    def test_undo_refuses_when_changed_again(self) -> None:
        res = self.call("change_settings", {"changes": {"temperature": 0.3}})
        self.call("change_settings", {"changes": {"temperature": 0.5}})
        with self.assertRaises(hs.SettingError):
            self.run_async(hs.undo(res["change_id"]))

    def test_save_preset_after_apply(self) -> None:
        self.call("change_settings", {"changes": {"temperature": 0.2}})
        res = self.call("save_preset", {"name": "Calm"})
        self.assertEqual(res["status"], "pending")
        self.run_async(hs.apply(res["change_id"]))
        presets = self.run_async(hs.all_presets())
        self.assertEqual(presets["custom-calm"]["temperature"], 0.2)

    def test_turning_a_tool_on_or_switching_preset_waits_for_apply(self) -> None:
        self.call("change_settings", {"changes": {"tools.web_search": False}})
        self.assertEqual(self.call("change_settings", {"changes": {"tools.web_search": True}})["status"], "pending")
        self.assertEqual(self.call("change_settings", {"changes": {"preset": "sandbox"}})["status"], "pending")

    def test_apply_merges_list_changes_made_while_waiting(self) -> None:
        res = self.call("change_settings", {"changes": {"tools.repo_sandbox": True}})
        self.call("change_settings", {"changes": {"tools.fetch_url": False}})
        self.run_async(hs.apply(res["change_id"]))
        tools = self.params()["enabled_tools"]
        self.assertIn("repo_sandbox", tools)
        self.assertNotIn("fetch_url", tools)
        self.run_async(hs.undo(res["change_id"]))
        tools = self.params()["enabled_tools"]
        self.assertNotIn("repo_sandbox", tools)
        self.assertNotIn("fetch_url", tools)

    def test_bad_idle_value_is_an_error_not_a_crash(self) -> None:
        res = self.call("change_settings", {"changes": {"idle_stop_minutes": "never"}})
        self.assertIn("idle_stop_minutes", res["errors"][0])

    def test_saving_params_keeps_chat_order(self) -> None:
        before = self.run_async(db.get_conversation(self.conv_id))["updated_at"]
        self.call("change_settings", {"changes": {"temperature": 0.4}})
        self.assertEqual(self.run_async(db.get_conversation(self.conv_id))["updated_at"], before)

    def test_a_long_preset_name_is_refused(self) -> None:
        params = self.run_async(hs.all_presets())["thinking"]
        with self.assertRaises(hs.SettingError):
            self.run_async(hs.save_preset(None, "x" * 17, source="user", snapshot=params))

    def test_preset_name_without_letters_gets_an_id(self) -> None:
        res = self.call("save_preset", {"name": "!!!"})
        self.run_async(hs.apply(res["change_id"]))
        ids = [k for k in self.run_async(hs.all_presets()) if k.startswith("custom-")]
        self.assertEqual(len(ids), 1)
        self.assertGreater(len(ids[0]), len("custom-"))

    def test_get_settings_hides_folders_without_repo_sandbox(self) -> None:
        with mock.patch.object(hs.sandbox, "load_policy", lambda: {"allowed_dirs": ["/home/me/secret"]}):
            out = self.call("get_settings", {})
        self.assertNotIn("/home/me/secret", json.dumps(out))

    def test_huge_or_empty_values_are_errors(self) -> None:
        res = self.call("change_settings", {"changes": {"top_k": "1e309", "idle_stop_minutes": "inf"}})
        self.assertEqual(len(res["errors"]), 2)
        res = self.call("change_settings", {"changes": "{not json"})
        self.assertIn("text", res)

    def test_sandbox_folders_need_repo_sandbox_on(self) -> None:
        res = self.call("change_settings", {"changes": {"sandbox_add_folder": "/tmp"}})
        self.assertIn("Repo sandbox", res["errors"][0])

    def test_built_in_names_cannot_be_reused(self) -> None:
        res = self.call("save_preset", {"name": "Coding"})
        self.assertIn("built-in", res["text"])

    def test_apply_twice_is_refused(self) -> None:
        res = self.call("change_settings", {"changes": {"auto_titles": False}})
        self.run_async(hs.apply(res["change_id"]))
        with self.assertRaises(hs.SettingError):
            self.run_async(hs.apply(res["change_id"]))

    def test_reset_to_current_preset_after_edits(self) -> None:
        self.call("change_settings", {"changes": {"temperature": 0.2}})
        res = self.call("change_settings", {"changes": {"preset": "general"}})
        self.assertEqual(res["status"], "pending")
        self.assertIn("(modified)", res["items"][0])

    def test_presets_with_similar_names_stay_apart(self) -> None:
        params = {**hs.preset_params(hs.PRESETS["fast"]), "system_prompt": "x"}

        def save(name: str, temperature: float) -> None:
            self.run_async(hs.save_preset(None, name, source="user", snapshot={**params, "temperature": temperature}))

        for name, temperature in (("C++", 0.1), ("C#", 0.2), ("C", 0.3), ("c#", 0.4)):
            save(name, temperature)
        saved = {p["name"]: (p["id"], p["temperature"]) for p in self.run_async(hs.custom_presets()).values()}
        self.assertEqual(saved, {"C++": ("custom-c", 0.1), "c#": ("custom-c-2", 0.4), "C": ("custom-c-3", 0.3)})

    def test_deleted_preset_can_be_brought_back(self) -> None:
        params = {**hs.preset_params(hs.PRESETS["fast"]), "system_prompt": "x"}
        self.run_async(hs.save_preset(None, "Calm", source="user", snapshot=params))
        self.run_async(db.set_app_setting("default_preset", "custom-calm"))
        self.assertTrue(self.run_async(hs.delete_preset("custom-calm")))
        self.assertEqual(self.run_async(db.get_app_setting("default_preset")), "thinking")
        change = self.run_async(db.list_setting_changes(None, 1))[0]
        self.assertEqual((change["items"][0]["label"], change["items"][0]["old"]), ("Delete preset", "Calm"))
        self.run_async(hs.undo(change["id"]))
        self.assertIn("custom-calm", self.run_async(hs.custom_presets()))
        self.assertEqual(self.run_async(db.get_app_setting("default_preset")), "custom-calm")

    def test_undoing_a_saved_preset_resets_default(self) -> None:
        res = self.call("save_preset", {"name": "Calm"})
        self.run_async(hs.apply(res["change_id"]))
        self.run_async(db.set_app_setting("default_preset", "custom-calm"))
        self.run_async(hs.undo(res["change_id"]))
        self.assertEqual(self.run_async(db.get_app_setting("default_preset")), "thinking")

    def test_failed_write_is_not_recorded_as_applied(self) -> None:
        with mock.patch.object(hs, "save_chat_snapshot", mock.AsyncMock(side_effect=OSError("disk full"))):
            with self.assertRaises(hs.SettingError):
                self.run_async(hs.propose(self.conv_id, {"temperature": 0.5}, source="model"))
        self.assertEqual(self.run_async(db.list_setting_changes(self.conv_id)), [])

    def test_deleting_a_chat_removes_its_changes(self) -> None:
        self.call("change_settings", {"changes": {"temperature": 0.5}})
        self.run_async(db.delete_conversation(self.conv_id))
        self.assertEqual(self.run_async(db.list_setting_changes(self.conv_id)), [])


if __name__ == "__main__":
    unittest.main()
