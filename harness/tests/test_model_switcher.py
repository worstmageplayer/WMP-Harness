import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HARNESS_DIR = Path(__file__).resolve().parents[1]
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from fastapi.testclient import TestClient

from app import docker_control
from app.main import app


def _create_fake_gguf(path: Path, size_bytes: int = 4096) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"GGUF" + b"\x00" * max(0, size_bytes - 4))


class ModelSwitcherTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(prefix="wmp_models_")
        self.root = Path(self._tmpdir.name).resolve()
        self.models_dir = self.root / "models"
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.env_file = self.root / ".env"
        self.env_example = self.root / ".env.example"
        self.env_example.write_text(
            "MODEL_REPO=unsloth/Qwen4-35B-A3B-GGUF\n"
            "MODEL_QUANT=UD-Q3_K_XL\n"
            "MODEL_ALIAS=Qwen4-35B-A3B\n"
            "CTX_SIZE=32768\n"
            "VRAM_FIT_TARGET_MIB=1024\n"
            "CPU_THREADS=12\n"
            "IDLE_STOP_MINUTES=0\n"
            "LLAMA_EXTRA_ARGS=--load-mode mmap --lazy-mode on\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_multi_repo_discovery_and_repo_scoped_presets(self) -> None:
        # 1. Qwen4 repo with 1 complete sharded quant
        qwen_snap = self.models_dir / "models--unsloth--Qwen4-35B-A3B-GGUF" / "snapshots" / "rev1"
        _create_fake_gguf(qwen_snap / "UD-Q3_K_XL" / "Qwen4-35B-A3B-UD-Q3_K_XL-00001-of-00002.gguf")
        _create_fake_gguf(qwen_snap / "UD-Q3_K_XL" / "Qwen4-35B-A3B-UD-Q3_K_XL-00002-of-00002.gguf")

        # 2. Generic Llama repo (including "--" inside repo name) with Q4_K_M and incomplete Q8_0
        llama_snap = self.models_dir / "models--bartowski--Llama-3.3--70B-Instruct-GGUF" / "snapshots" / "rev2"
        _create_fake_gguf(llama_snap / "Llama-3.3--70B-Instruct-Q4_K_M.gguf")
        (llama_snap / "Llama-3.3--70B-Instruct-Q8_0.gguf.incomplete").parent.mkdir(parents=True, exist_ok=True)
        (llama_snap / "Llama-3.3--70B-Instruct-Q8_0.gguf.incomplete").write_bytes(b"part")

        discovered = docker_control._discover_all_cached_repos(self.models_dir)
        self.assertEqual(
            discovered,
            [
                "bartowski/Llama-3.3--70B-Instruct-GGUF",
                "unsloth/Qwen4-35B-A3B-GGUF",
            ],
        )

        # Qwen4 presets must NOT leak into generic Llama repo
        llama_quants = docker_control.list_model_quants(
            models_dir=self.models_dir,
            model_repo="bartowski/Llama-3.3--70B-Instruct-GGUF",
            active_quant="",
        )
        llama_ids = [q["id"] for q in llama_quants]
        self.assertIn("Q4_K_M", llama_ids)
        self.assertIn("Q8_0", llama_ids)
        self.assertNotIn("UD-Q3_K_XL", llama_ids)

        q4_entry = next(q for q in llama_quants if q["id"] == "Q4_K_M")
        q8_entry = next(q for q in llama_quants if q["id"] == "Q8_0")
        self.assertTrue(q4_entry["downloaded"])
        self.assertTrue(q4_entry["complete"])
        self.assertTrue(q8_entry["downloaded"])
        self.assertFalse(q8_entry["complete"])

        repos = docker_control.list_model_repos(
            models_dir=self.models_dir,
            active_repo="unsloth/Qwen4-35B-A3B-GGUF",
            active_quant="UD-Q3_K_XL",
            active_alias="Qwen4-35B-A3B",
        )
        self.assertEqual(len(repos), 2)
        self.assertTrue(repos[0]["active"])
        self.assertEqual(repos[0]["repo"], "unsloth/Qwen4-35B-A3B-GGUF")
        self.assertEqual(repos[1]["repo"], "bartowski/Llama-3.3--70B-Instruct-GGUF")
        self.assertEqual(repos[1]["alias"], "Llama-3.3--70B-Instruct")
        self.assertFalse(repos[1]["active"])

    def test_validators_and_alias_derivation(self) -> None:
        self.assertEqual(
            docker_control.validate_repo_name("  unsloth/Qwen4-35B-A3B-GGUF  "),
            "unsloth/Qwen4-35B-A3B-GGUF",
        )
        for bad_repo in ("", "no-slash", "../evil/repo", "a/b/c", "owner/repo name", "a\\b/c"):
            with self.assertRaises(ValueError):
                docker_control.validate_repo_name(bad_repo)

        self.assertEqual(
            docker_control.validate_extra_args("  --load-mode   mmap  --lazy-mode on "),
            "--load-mode mmap --lazy-mode on",
        )
        self.assertEqual(docker_control.validate_extra_args("   "), "")
        for bad_args in (
            "--flag; rm -rf /",
            "--flag | cat /etc/passwd",
            "$(whoami)",
            "`id`",
            "--flag\n--other",
            '--flag="quoted"',
        ):
            with self.assertRaises(ValueError):
                docker_control.validate_extra_args(bad_args)

        self.assertEqual(docker_control.derive_model_alias("bartowski/Llama-3.3-70B-Instruct-GGUF"), "Llama-3.3-70B-Instruct")
        self.assertEqual(docker_control.derive_model_alias("org/my_model_gguf"), "my_model")

    def test_switch_model_same_repo_and_cross_repo(self) -> None:
        async def _fake_restart():
            return {"ok": True, "action": "restart", "exit_code": 0, "stdout": "", "stderr": ""}

        with (
            mock.patch.object(docker_control, "ENV_FILE", self.env_file),
            mock.patch.object(docker_control, "ENV_EXAMPLE_FILE", self.env_example),
            mock.patch.object(docker_control, "PROJECT_ROOT", self.root),
            mock.patch.object(docker_control, "restart_llama", side_effect=_fake_restart),
        ):
            # Same-repo quant switch preserves custom MODEL_ALIAS and emits no warning
            docker_control.write_env_settings({"MODEL_ALIAS": "MyCustomAlias"})
            res_same = asyncio.run(docker_control.switch_model(quant="UD-IQ4_XS"))
            self.assertTrue(res_same["ok"])
            self.assertFalse(res_same["repo_changed"])
            self.assertIsNone(res_same["warning"])
            self.assertEqual(res_same["settings"]["MODEL_QUANT"], "UD-IQ4_XS")
            self.assertEqual(res_same["settings"]["MODEL_ALIAS"], "MyCustomAlias")

            # Cross-repo switch updates MODEL_REPO, auto-derives MODEL_ALIAS, and warns about LLAMA_EXTRA_ARGS
            res_cross = asyncio.run(
                docker_control.switch_model(
                    quant="Q4_K_M",
                    model_repo="bartowski/Llama-3.3-70B-Instruct-GGUF",
                )
            )
            self.assertTrue(res_cross["ok"])
            self.assertTrue(res_cross["repo_changed"])
            self.assertIsNotNone(res_cross["warning"])
            self.assertEqual(res_cross["model_repo"], "bartowski/Llama-3.3-70B-Instruct-GGUF")
            self.assertEqual(res_cross["model_alias"], "Llama-3.3-70B-Instruct")
            self.assertEqual(res_cross["quant"], "Q4_K_M")

    def test_api_models_switch_and_settings_clear_extra_args(self) -> None:
        async def _fake_restart():
            return {"ok": True, "action": "restart", "exit_code": 0, "stdout": "", "stderr": ""}

        with (
            mock.patch.object(docker_control, "ENV_FILE", self.env_file),
            mock.patch.object(docker_control, "ENV_EXAMPLE_FILE", self.env_example),
            mock.patch.object(docker_control, "PROJECT_ROOT", self.root),
            mock.patch.object(docker_control, "restart_llama", side_effect=_fake_restart),
        ):
            client = TestClient(app)

            # Set extra args via /api/settings
            r_set = client.post(
                "/api/settings",
                json={"LLAMA_EXTRA_ARGS": "--spec-type draft-mtp"},
            )
            self.assertEqual(r_set.status_code, 200)
            self.assertEqual(r_set.json()["settings"]["LLAMA_EXTRA_ARGS"], "--spec-type draft-mtp")

            # Clear extra args explicitly to ""
            r_clear = client.post("/api/settings", json={"LLAMA_EXTRA_ARGS": ""})
            self.assertEqual(r_clear.status_code, 200)
            self.assertEqual(r_clear.json()["settings"]["LLAMA_EXTRA_ARGS"], "")

            r_get = client.get("/api/settings")
            self.assertEqual(r_get.status_code, 200)
            self.assertEqual(r_get.json()["settings"]["LLAMA_EXTRA_ARGS"], "")

            # Reject shell metacharacters in LLAMA_EXTRA_ARGS
            r_bad = client.post("/api/settings", json={"LLAMA_EXTRA_ARGS": "--foo; rm -rf /"})
            self.assertEqual(r_bad.status_code, 400)

            # Switch via /api/models/switch
            r_sw = client.post(
                "/api/models/switch",
                json={"model_repo": "bartowski/Mistral-Small-24B-Instruct-2501-GGUF", "quant": "Q4_K_M"},
            )
            self.assertEqual(r_sw.status_code, 200)
            sw_body = r_sw.json()
            self.assertTrue(sw_body["ok"])
            self.assertEqual(sw_body["model_repo"], "bartowski/Mistral-Small-24B-Instruct-2501-GGUF")
            self.assertEqual(sw_body["model_alias"], "Mistral-Small-24B-Instruct-2501")
            self.assertEqual(sw_body["quant"], "Q4_K_M")


if __name__ == "__main__":
    unittest.main()
