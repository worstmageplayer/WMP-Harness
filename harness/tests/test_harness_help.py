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

from app import harness_help, tools
from app.config import PRESETS

SAMPLE_GUIDE = """# Guide

Intro text that is not a topic.

## Overview
WMP Harness runs a local model. More text.

## Context
The context window is how many tokens the model sees. Compact summarises old turns.

## Settings
Server settings edit .env. Context size sets the window. Quant picks the compression.
"""


class GuideLookupTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="wmp_guide_")
        self.path = Path(self._tmp.name) / "guide.md"
        self.path.write_text(SAMPLE_GUIDE, encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_sections_parsed_from_level_two_headings(self) -> None:
        sections = harness_help.load_sections(self.path)
        self.assertEqual([s["slug"] for s in sections], ["overview", "context", "settings"])
        self.assertEqual(sections[0]["summary"], "WMP Harness runs a local model.")
        self.assertNotIn("Intro text", sections[0]["body"])

    def test_exact_slug_returns_only_that_section(self) -> None:
        out = harness_help.lookup("Context", self.path)
        self.assertTrue(out.startswith("## Context"))
        self.assertNotIn("## Settings", out)

    def test_index_lists_all_topics(self) -> None:
        for q in ("", "index", "topics"):
            out = harness_help.lookup(q, self.path)
            self.assertIn("- overview:", out)
            self.assertIn("- settings:", out)

    def test_keyword_search_finds_best_section(self) -> None:
        out = harness_help.lookup("what is a quant", self.path)
        self.assertTrue(out.startswith("## Settings"))
        self.assertIn("Other topics:", out)

    def test_short_word_does_not_substring_match(self) -> None:
        guide = "# Guide\n\n## Alpha\nParameters and diagrams.\n\n## Beta\nRAM usage and swap.\n"
        self.path.write_text(guide, encoding="utf-8")
        out = harness_help.lookup("ram", self.path)
        self.assertTrue(out.startswith("## Beta"))
        self.assertNotIn("## Alpha", out)

    def test_no_match_falls_back_to_index(self) -> None:
        out = harness_help.lookup("zebra", self.path)
        self.assertIn("No section matched 'zebra'", out)
        self.assertIn("- context:", out)

    def test_missing_guide_reports_error(self) -> None:
        out = harness_help.lookup("context", Path(self._tmp.name) / "missing.md")
        self.assertTrue(out.startswith("Error:"))


class RealGuideTests(unittest.TestCase):
    def test_real_guide_has_core_topics(self) -> None:
        slugs = harness_help.topic_slugs()
        for slug in ("overview", "chat", "presets", "tools", "context", "model", "settings", "sandbox", "troubleshooting"):
            self.assertIn(slug, slugs)

    def test_real_guide_sections_stay_small(self) -> None:
        for s in harness_help.load_sections():
            self.assertLess(len(s["body"]), 4000, s["slug"])


class ToolWiringTests(unittest.TestCase):
    def test_group_exposes_both_tools(self) -> None:
        names = [s["function"]["name"] for s in tools.get_enabled_tool_schemas(["harness_help"])]
        self.assertEqual(names, ["harness_help", "harness_status"])

    def test_help_description_lists_topics(self) -> None:
        schema = tools.get_enabled_tool_schemas(["harness_help"])[0]
        self.assertIn("sandbox", schema["function"]["description"])

    def test_every_preset_enables_help(self) -> None:
        for preset in PRESETS.values():
            self.assertIn("harness_help", preset["default_tools"])
            self.assertIn("harness_help", preset["system_prompt"])
            self.assertIn("harness_status", preset["system_prompt"])

    def test_execute_harness_help(self) -> None:
        out = asyncio.run(tools.execute_tool("harness_help", {"topic": "context"}))
        self.assertTrue(out.startswith("## Context"))

    def test_execute_harness_status_with_chat_context(self) -> None:
        async def fake_llama():
            return {"state": "ready", "detail": "Model loaded and ready.", "n_ctx": 32768}

        async def fake_docker():
            return {"state": "running", "running": True}

        async def fake_gpu():
            return {"available": True, "name": "RTX", "vram_used_mib": 1000.0, "vram_total_mib": 24000.0}

        context = {
            "preset": "fast",
            "gen": {"enable_thinking": False, "temperature": 0.7, "max_tokens": 0},
            "step_limit": 6,
            "enabled_tools": ["harness_help"],
            "compacted": True,
            "message_count": 4,
        }
        with mock.patch.object(harness_help, "get_llama_status", fake_llama), \
            mock.patch.object(harness_help, "get_container_status", fake_docker), \
            mock.patch.object(harness_help, "get_gpu_telemetry", fake_gpu), \
            mock.patch.object(harness_help.sandbox, "get_sandbox_summary", return_value={"bwrap_available": True}):
            out = json.loads(asyncio.run(tools.execute_tool("harness_status", {}, context)))

        self.assertEqual(out["server"]["state"], "ready")
        self.assertEqual(out["model"]["loaded_context"], 32768)
        self.assertIn("hf_token_configured", out["model"])
        self.assertEqual(out["gpu"]["name"], "RTX")
        self.assertEqual(out["this_chat"]["preset"], "Fast")
        self.assertEqual(out["this_chat"]["max_output_tokens"], "no limit")
        self.assertTrue(out["this_chat"]["compacted"])
        self.assertEqual(out["this_chat"]["message_count"], 4)

    def test_status_survives_failing_probe_and_reports_errors(self) -> None:
        async def boom():
            raise RuntimeError("docker down")

        async def fake_gpu():
            return {"available": False}

        with mock.patch.object(harness_help, "get_llama_status", boom), \
            mock.patch.object(harness_help, "get_container_status", boom), \
            mock.patch.object(harness_help, "get_gpu_telemetry", fake_gpu), \
            mock.patch.object(harness_help.sandbox, "get_sandbox_summary", return_value={}):
            out = asyncio.run(harness_help.status("bogus"))
        self.assertEqual(out["server"]["state"], "unknown")
        self.assertIn("docker down", out["server"]["error"])
        self.assertIn("docker down", out["server"]["container_error"])
        self.assertEqual(out["gpu"], {"available": False})
        self.assertNotIn("this_chat", out)

    def test_system_part_hides_paths_without_sandbox_tool(self) -> None:
        async def fake_telemetry():
            return {
                "cpu": {"cores_physical": 8, "cores_logical": 16, "total_pct": 5.0},
                "ram": {"total_gb": 64.0, "used_gb": 10.0, "available_gb": 54.0, "percent": 15.6},
                "swap": {"total_gb": 8.0, "used_gb": 0.0, "percent": 0.0},
                "gpu": {"available": True, "name": "RTX", "vram_total_mib": 24000.0, "power_w": 50.0},
            }

        with mock.patch.object(harness_help, "get_telemetry", fake_telemetry):
            out = json.loads(asyncio.run(tools.execute_tool("harness_status", {"part": "system"})))
        self.assertEqual(out["cpu"]["cores_logical"], 16)
        self.assertEqual(out["ram"]["total_gb"], 64.0)
        self.assertEqual(out["gpu"]["power_w"], 50.0)
        self.assertIn("free_gb", out["disk"]["data"])
        self.assertNotIn("path", out["disk"]["data"])

    def test_models_part_hides_models_dir_without_sandbox_tool(self) -> None:
        catalog = {
            "models_dir": "/m",
            "model_repo": "a/b-GGUF",
            "active_quant": "Q4_K_M",
            "repos": [
                {
                    "repo": "a/b-GGUF",
                    "alias": "B",
                    "active": True,
                    "total_size_gb": 20.5,
                    "quants": [{"id": "Q4_K_M", "downloaded": True, "complete": True, "size_gb": 20.5, "est_gb": 21.0, "active": True}],
                }
            ],
        }

        async def fake_fit():
            return {"max_fit_ctx": 65536, "limiting_factor": "vram", "quant_est_gb": 21.0, "summary": "fits 64k"}

        with mock.patch.object(harness_help, "get_models_catalog", return_value=catalog), \
            mock.patch.object(harness_help, "estimate_max_context", fake_fit):
            out = asyncio.run(harness_help.status("models"))
            out_with_sb = asyncio.run(harness_help.status("models", {"enabled_tools": ["repo_sandbox"]}))
        self.assertEqual(out["library"][0]["quants"][0]["size_gb"], 20.5)
        self.assertEqual(out["max_context_estimate"]["max_fit_ctx"], 65536)
        self.assertNotIn("models_dir", out)
        self.assertEqual(out_with_sb["models_dir"], "/m")

    def test_sandbox_part_gates_host_paths(self) -> None:
        payload = {
            "bwrap": {"available": True, "version": "0.9"},
            "allowed_dirs": [{"path": "/code", "risk": "safe", "exists": True}],
            "repos": [{"name": "app", "path": "/code/app", "branch": "main", "dirty": False, "active_workbenches": ["app"]}],
            "workbenches": [
                {"name": "app", "source_repo": "/code/app", "agent_branch": "wmp/fix", "target_branch": "main", "commits_ahead": 2, "dirty": False, "stale": False, "size_mb": 3.0}
            ],
            "workbench_size_mb": 3.0,
            "max_workbench_mb": 2048,
            "prune_days": 3,
        }
        with mock.patch.object(harness_help.sandbox, "get_sandbox_status", return_value=payload):
            hidden = asyncio.run(harness_help.status("sandbox", {"enabled_tools": ["harness_help", "web_search"]}))
            shown = asyncio.run(harness_help.status("sandbox", {"enabled_tools": ["harness_help", "repo_sandbox"]}))

        self.assertNotIn("path", hidden["readable_folders"][0])
        self.assertNotIn("path", hidden["repos"][0])
        self.assertNotIn("source_repo", hidden["workbenches"][0])
        self.assertEqual(hidden["repos"][0]["branch"], "main")
        self.assertEqual(hidden["workbenches"][0]["branch"], "wmp/fix")
        self.assertTrue(hidden["workbenches"][0]["ready_for_review"])
        self.assertEqual(hidden["disk_mb"], {"used": 3.0, "max": 2048})

        self.assertEqual(shown["readable_folders"][0]["path"], "/code")
        self.assertEqual(shown["repos"][0]["path"], "/code/app")
        self.assertEqual(shown["workbenches"][0]["source_repo"], "/code/app")

    def test_all_part_deduplicates_hardware_fields(self) -> None:
        async def fake_llama():
            return {"state": "ready", "detail": "ok", "n_ctx": 32768}

        async def fake_docker():
            return {"state": "running"}

        async def fake_telemetry():
            return {"cpu": {"cores_logical": 8}, "ram": {"total_gb": 32.0}, "swap": {}, "gpu": {"available": False}}

        async def fake_fit():
            return {"max_fit_ctx": 32768}

        gpu_mock = mock.AsyncMock()
        with mock.patch.object(harness_help, "get_llama_status", fake_llama), \
            mock.patch.object(harness_help, "get_container_status", fake_docker), \
            mock.patch.object(harness_help, "get_gpu_telemetry", gpu_mock), \
            mock.patch.object(harness_help, "get_telemetry", fake_telemetry), \
            mock.patch.object(harness_help, "get_models_catalog", return_value={"repos": []}), \
            mock.patch.object(harness_help, "estimate_max_context", fake_fit), \
            mock.patch.object(harness_help.sandbox, "get_sandbox_status", return_value={}):
            out = asyncio.run(harness_help.status("all"))

        gpu_mock.assert_not_called()
        self.assertNotIn("gpu", out)
        self.assertNotIn("memory", out)
        self.assertIn("system", out)
        self.assertIn("models", out)
        self.assertIn("sandbox", out)

    def test_reference_sections_found_by_keywords(self) -> None:
        self.assertTrue(tools_lookup("qwen recommended temperature").startswith("## Qwen"))
        self.assertTrue(tools_lookup("what does min-p do").startswith("## Sampling"))

    def test_presets_part_lists_builtin_and_custom(self) -> None:
        custom = {
            "custom-calm": {
                **PRESETS["fast"],
                "id": "custom-calm",
                "name": "Calm",
                "custom": True,
                "temperature": 0.2,
            }
        }

        async def fake_custom():
            return custom

        async def fake_setting(key, default=None):
            return "custom-calm" if key == "default_preset" else default

        with mock.patch.object(harness_help.harness_settings, "custom_presets", fake_custom), \
            mock.patch.object(harness_help.db, "get_app_setting", fake_setting):
            out = json.loads(asyncio.run(tools.execute_tool("harness_status", {"part": "presets"})))

        names = [p["name"] for p in out["presets"]]
        self.assertEqual(names, [p["name"] for p in PRESETS.values()] + ["Calm"])
        calm = out["presets"][-1]
        self.assertTrue(calm["custom"])
        self.assertEqual(calm["temperature"], 0.2)
        self.assertIn("Harness help", calm["tools"])
        self.assertEqual(out["for_new_chats"], "Calm")


def tools_lookup(q: str) -> str:
    return asyncio.run(tools.execute_tool("harness_help", {"topic": q}))


if __name__ == "__main__":
    unittest.main()
