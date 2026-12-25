import asyncio
import sys
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest import mock

HARNESS_DIR = Path(__file__).resolve().parents[1]
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from fastapi.testclient import TestClient

from app import docker_control
from app.main import app


def _fake_vm(gib: float) -> SimpleNamespace:
    return SimpleNamespace(total=int(gib * (1024**3)))


def _fake_gpu(
    available: bool = True,
    name: str = "NVIDIA GeForce RTX GPU",
    vram_total_mib: float | None = 8188.0,
) -> dict:
    return {
        "available": available,
        "name": name if available else None,
        "gpu_util_pct": 0.0 if available else None,
        "vram_used_mib": 1000.0 if available else None,
        "vram_total_mib": vram_total_mib if available else None,
        "vram_pct": 12.2 if available else None,
        "temp_c": 45.0 if available else None,
        "power_w": 10.0 if available else None,
        "power_limit_w": 60.0 if available else None,
    }


class MaxContextEstimatorTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        empty = Path(tmp.name)
        for name, value in (("ENV_FILE", empty / ".env"), ("resolve_models_dir", lambda models_dir=None: models_dir or empty)):
            patch = mock.patch.object(docker_control, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_monotonic_across_quants_and_headroom(self):
        async def _gpu():
            return _fake_gpu(True, "NVIDIA GeForce RTX GPU", 8188.0)

        with (
            mock.patch.object(docker_control.system_monitor, "get_gpu_telemetry", side_effect=_gpu),
            mock.patch.object(docker_control.system_monitor, "memory_taken_by_others", return_value={}),
            mock.patch.object(docker_control.psutil, "virtual_memory", return_value=_fake_vm(31.0)),
            mock.patch.object(docker_control, "list_model_quants", return_value=[]),
        ):
            r_q3_1024 = asyncio.run(docker_control.estimate_max_context("UD-Q3_K_XL", 1024))
            r_iq4_1024 = asyncio.run(docker_control.estimate_max_context("UD-IQ4_XS", 1024))
            r_q4_1024 = asyncio.run(docker_control.estimate_max_context("UD-Q4_K_XL", 1024))
            r_q3_3072 = asyncio.run(docker_control.estimate_max_context("UD-Q3_K_XL", 3072))
            r_q4_3072 = asyncio.run(docker_control.estimate_max_context("UD-Q4_K_XL", 3072))

        self.assertGreaterEqual(r_q3_1024["max_fit_ctx"], r_iq4_1024["max_fit_ctx"])
        self.assertGreaterEqual(r_iq4_1024["max_fit_ctx"], r_q4_1024["max_fit_ctx"])
        self.assertGreater(r_q3_1024["max_fit_ctx"], r_q3_3072["max_fit_ctx"])
        self.assertGreater(r_q4_1024["max_fit_ctx"], r_q4_3072["max_fit_ctx"])

        for res in (r_q3_1024, r_iq4_1024, r_q4_1024, r_q3_3072, r_q4_3072):
            ctx = res["max_fit_ctx"]
            self.assertGreaterEqual(ctx, 4096)
            self.assertLessEqual(ctx, 262144)
            self.assertEqual(res["limiting_factor"], "vram")
            self.assertIn(ctx, res["presets"])
            self.assertEqual(res["presets"], sorted(set(res["presets"])))
            self.assertTrue(all(p <= ctx for p in res["presets"]))

    def test_no_gpu_fallback_and_clamping(self):
        async def _no_gpu():
            return _fake_gpu(False, "", None)

        with (
            mock.patch.object(docker_control.system_monitor, "get_gpu_telemetry", side_effect=_no_gpu),
            mock.patch.object(docker_control.system_monitor, "memory_taken_by_others", return_value={}),
            mock.patch.object(docker_control.psutil, "virtual_memory", return_value=_fake_vm(16.0)),
            mock.patch.object(docker_control, "list_model_quants", return_value=[]),
        ):
            res = asyncio.run(docker_control.estimate_max_context("UD-Q3_K_XL", 1024))

        self.assertIsNone(res["gpu_name"])
        self.assertIsNone(res["vram_total_mib"])
        self.assertEqual(res["limiting_factor"], "ram")
        self.assertGreaterEqual(res["max_fit_ctx"], 4096)
        self.assertIn("No GPU detected", res["summary"])

    def test_model_ceiling_and_min_clamp_and_zero_headroom(self):
        async def _big_gpu():
            return _fake_gpu(True, "NVIDIA RTX 6000 Ada", 49152.0)

        with (
            mock.patch.object(docker_control.system_monitor, "get_gpu_telemetry", side_effect=_big_gpu),
            mock.patch.object(docker_control.system_monitor, "memory_taken_by_others", return_value={}),
            mock.patch.object(docker_control.psutil, "virtual_memory", return_value=_fake_vm(128.0)),
            mock.patch.object(docker_control, "list_model_quants", return_value=[]),
        ):
            hi = asyncio.run(docker_control.estimate_max_context("UD-Q3_K_XL", 0))
            lo = asyncio.run(docker_control.estimate_max_context("UD-Q4_K_XL", 60000))

        self.assertEqual(hi["max_fit_ctx"], 262144)
        self.assertEqual(hi["limiting_factor"], "model_ceiling")
        self.assertEqual(hi["vram_fit_target_mib"], 0)
        self.assertEqual(lo["max_fit_ctx"], 4096)
        self.assertEqual(lo["presets"], [4096])

    def test_cached_quant_size_and_custom_quant_fallback(self):
        async def _gpu():
            return _fake_gpu(True, "NVIDIA GeForce RTX GPU", 8188.0)

        cached = [
            {
                "id": "UD-CUSTOM_Q",
                "complete": True,
                "size_gb": 18.5,
                "est_gb": None,
            }
        ]
        with (
            mock.patch.object(docker_control.system_monitor, "get_gpu_telemetry", side_effect=_gpu),
            mock.patch.object(docker_control.system_monitor, "memory_taken_by_others", return_value={}),
            mock.patch.object(docker_control.psutil, "virtual_memory", return_value=_fake_vm(31.0)),
            mock.patch.object(docker_control, "list_model_quants", return_value=cached),
        ):
            r_cached = asyncio.run(
                docker_control.estimate_max_context(
                    "UD-CUSTOM_Q",
                    1024,
                    model_repo="unsloth/Qwen4-35B-A3B-GGUF",
                )
            )
            r_unknown = asyncio.run(
                docker_control.estimate_max_context(
                    "UNKNOWN_QUANT_X",
                    1024,
                    model_repo="unsloth/Qwen4-35B-A3B-GGUF",
                )
            )
            r_generic = asyncio.run(
                docker_control.estimate_max_context(
                    "Q4_K_M",
                    1024,
                    model_repo="bartowski/Llama-3.3-70B-Instruct-GGUF",
                )
            )

        self.assertEqual(r_cached["quant_est_gb"], 18.5)
        self.assertEqual(r_unknown["quant_est_gb"], 29.0)
        self.assertEqual(r_generic["quant_est_gb"], 16.0)
        self.assertEqual(r_generic["model_repo"], "bartowski/Llama-3.3-70B-Instruct-GGUF")

    def test_model_header_and_memory_in_use_change_the_estimate(self):
        def fit(**extra):
            return docker_control.fit_context(29.0, _fake_gpu(), 31.0 * 1024**3, 1024, **extra)["raw_max"]

        base = fit()
        self.assertEqual(fit(bytes_per_token=26 * 1024.0), base)
        self.assertGreater(fit(bytes_per_token=13 * 1024.0), base)
        self.assertLess(fit(taken={"vram_mib": 1500.0, "ram_mib": 0.0}), base)
        self.assertLess(fit(taken={"vram_mib": 0.0, "ram_mib": 25000.0}), base)
        self.assertEqual(fit(model_max=8192), 8192)

    def test_downloaded_model_header_is_used(self):
        header = {"general.architecture": "x", "x.context_length": 1048576}
        with (
            mock.patch.object(docker_control.system_monitor, "get_gpu_telemetry", new=mock.AsyncMock(return_value=_fake_gpu(True, "big", 98304.0))),
            mock.patch.object(docker_control.system_monitor, "memory_taken_by_others", return_value={}),
            mock.patch.object(docker_control.psutil, "virtual_memory", return_value=_fake_vm(256.0)),
            mock.patch.object(docker_control, "list_model_quants", return_value=[]),
            mock.patch.object(docker_control, "quant_header", return_value=header),
        ):
            res = asyncio.run(docker_control.estimate_max_context("UD-Q3_K_XL", 1024))
        self.assertEqual((res["model_max_ctx"], res["max_fit_ctx"]), (1048576, 1048576))

    def test_settings_and_max_context_endpoints_hide_hf_token(self):
        client = TestClient(app, base_url="http://127.0.0.1")
        with mock.patch.dict("os.environ", {"HF_TOKEN": "hf_secret_do_not_leak"}, clear=False):
            r_settings = client.get("/api/settings")
            self.assertEqual(r_settings.status_code, 200)
            body = r_settings.json()
            self.assertIn("settings", body)
            self.assertIn("max_context", body)
            self.assertNotIn("HF_TOKEN", body["settings"])
            self.assertNotIn("hf_secret_do_not_leak", r_settings.text)

            r_ctx = client.get("/api/settings/max-context?quant=UD-IQ4_XS&vram_fit_target_mib=2048")
            self.assertEqual(r_ctx.status_code, 200)
            ctx_body = r_ctx.json()
            self.assertEqual(ctx_body["quant"], "UD-IQ4_XS")
            self.assertEqual(ctx_body["vram_fit_target_mib"], 2048)
            self.assertGreaterEqual(ctx_body["max_fit_ctx"], 4096)
            self.assertLessEqual(ctx_body["max_fit_ctx"], 262144)


if __name__ == "__main__":
    unittest.main()
