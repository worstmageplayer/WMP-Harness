import asyncio
import functools
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HARNESS_DIR = Path(__file__).resolve().parents[1]
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

import httpx
from fastapi.testclient import TestClient

from app import docker_control, model_library
from app.main import app

REPO = "AtomicChat/Qwen4-35B-A3B-Uncensored-GGUF"
REV = "a" * 40


def _oid(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


SHARD1 = b"GGUF" + b"\x01" * 3000
SHARD2 = b"GGUF" + b"\x02" * 1000
SMALL = b"GGUF" + b"\x03" * 500
MMPROJ = b"GGUF" + b"\x04" * 95
TREE = [
    {"type": "file", "path": "README.md", "size": 10},
    {"type": "file", "path": "mmproj-F16.gguf", "size": 99, "lfs": {"oid": _oid(MMPROJ), "size": 99}},
    {"type": "file", "path": "mmproj-F32.gguf", "size": 199, "lfs": {"oid": "f" * 64, "size": 199}},
    {
        "type": "file",
        "path": "IQ3_S/Qwen4-35B-A3B-Uncensored-IQ3_S-00001-of-00002.gguf",
        "size": len(SHARD1),
        "lfs": {"oid": _oid(SHARD1), "size": len(SHARD1)},
    },
    {
        "type": "file",
        "path": "IQ3_S/Qwen4-35B-A3B-Uncensored-IQ3_S-00002-of-00002.gguf",
        "size": len(SHARD2),
        "lfs": {"oid": _oid(SHARD2), "size": len(SHARD2)},
    },
    {
        "type": "file",
        "path": "Qwen4-35B-A3B-Uncensored-Q2_K.gguf",
        "size": len(SMALL),
        "lfs": {"oid": _oid(SMALL), "size": len(SMALL)},
    },
]
BLOBS = {
    "mmproj-F16.gguf": MMPROJ,
    "IQ3_S/Qwen4-35B-A3B-Uncensored-IQ3_S-00001-of-00002.gguf": SHARD1,
    "IQ3_S/Qwen4-35B-A3B-Uncensored-IQ3_S-00002-of-00002.gguf": SHARD2,
    "Qwen4-35B-A3B-Uncensored-Q2_K.gguf": SMALL,
}


class FakeHub:
    def __init__(self) -> None:
        self.ranges: list[str | None] = []
        self.status_override: int | None = None
        self.failures: list[int | Exception] = []
        self.damaged: set[str] = set()
        self.tree = TREE

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == f"/api/models/{REPO}":
            return httpx.Response(200, json={"id": REPO, "sha": REV, "gguf": {"architecture": "qwen4exp"}})
        if path == f"/api/models/{REPO}/tree/{REV}":
            return httpx.Response(200, json=self.tree)
        if path.startswith("/api/models/"):
            return httpx.Response(404)
        prefix = f"/{REPO}/resolve/{REV}/"
        if path.startswith(prefix):
            if self.status_override:
                return httpx.Response(self.status_override)
            if self.failures:
                failure = self.failures.pop(0)
                if isinstance(failure, Exception):
                    raise failure
                return httpx.Response(failure)
            data = BLOBS[path[len(prefix) :]]
            if path[len(prefix) :] in self.damaged:
                data = b"X" * len(data)
            rng = request.headers.get("Range")
            self.ranges.append(rng)
            if rng:
                start = int(rng.split("=")[1].rstrip("-"))
                return httpx.Response(206, content=data[start:])
            return httpx.Response(200, content=data)
        return httpx.Response(404)


class ModelLibraryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="wmp_lib_")
        self.root = Path(self._tmp.name).resolve()
        self.models = self.root / "models"
        self.models.mkdir()
        self.env_file = self.root / ".env"
        self.env_file.write_text(
            "MODEL_REPO=unsloth/Qwen4-35B-A3B-GGUF\n"
            "MODEL_QUANT=UD-Q3_K_XL\n"
            "MODEL_ALIAS=Qwen4-35B-A3B\n"
            "LLAMA_EXTRA_ARGS=--load-mode mmap --spec-type draft-mtp\n",
            encoding="utf-8",
        )
        self.hub = FakeHub()
        real_client = httpx.AsyncClient

        async def _fake_restart():
            return {"ok": True, "action": "restart", "exit_code": 0, "stdout": "", "stderr": ""}

        async def _no_gpu():
            return {"available": False}

        for target, attr, value in (
            (docker_control, "ENV_FILE", self.env_file),
            (docker_control, "ENV_EXAMPLE_FILE", self.root / ".env.example"),
            (docker_control, "PROJECT_ROOT", self.root),
            (docker_control, "restart_llama", _fake_restart),
            (model_library, "PROFILES_FILE", self.root / "data" / "models.json"),
            (model_library.system_monitor, "get_gpu_telemetry", _no_gpu),
            (model_library, "_RETRY_WAITS_S", (0.0, 0.0)),
            (model_library.httpx, "AsyncClient", functools.partial(real_client, transport=httpx.MockTransport(self.hub.handler))),
        ):
            patcher = mock.patch.object(target, attr, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        model_library._info_cache.clear()
        model_library._job = None
        model_library._queue.clear()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _download(self, quant: str, extra_args: str | None = None) -> None:
        async def go():
            await model_library.start_download(REPO, quant, extra_args)
            await model_library._job.task

        asyncio.run(go())

    def test_damaged_model_list_falls_back_to_the_copy(self) -> None:
        path = model_library.PROFILES_FILE
        path.parent.mkdir(exist_ok=True)
        for flags in ("--x 1", "--x 2", "--x 3"):
            model_library.set_extra_args(REPO, flags)
        path.write_text('{"half', encoding="utf-8")
        self.assertEqual(model_library.get_profile(REPO)["extra_args"], "--x 2")
        model_library.set_extra_args(REPO, "--x 4")
        self.assertEqual(model_library.get_profile(REPO)["extra_args"], "--x 4")
        self.assertEqual(path.with_name("models.json.damaged").read_text(encoding="utf-8"), '{"half')
        self.assertEqual(model_library._read_profiles(model_library._backup_file())[model_library._key(REPO)]["extra_args"], "--x 2")

    def _row(self, quant: str) -> dict:
        rows = model_library.library_rows(docker_control.get_models_catalog())
        return next(r for r in rows if r["quant"] == quant)

    def test_parse_repo_ref(self) -> None:
        for ref in (
            REPO,
            f"{REPO}:IQ3_S",
            f"https://huggingface.co/{REPO}",
            f"https://huggingface.co/{REPO}/tree/main/IQ3_S",
            f"https://huggingface.co/{REPO}/blob/main/README.md?x=1",
            f"hf.co/{REPO}",
            f"huggingface.co/models/{REPO}",
        ):
            with self.subTest(ref=ref):
                self.assertEqual(model_library.parse_repo_ref(ref), REPO)
        for bad in ("", "nope", "https://example.com/a/b", "https://huggingface.co/onlyowner", "a/b/c", "a/../b"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                model_library.parse_repo_ref(bad)

    def test_lookup_groups_quants_and_skips_mmproj(self) -> None:
        res = asyncio.run(model_library.lookup(f"https://huggingface.co/{REPO}"))
        self.assertEqual(res["repo"], REPO)
        self.assertEqual(res["arch"], "qwen4exp")
        self.assertEqual(res["extra_args"], "")
        self.assertEqual([q["id"] for q in res["quants"]], ["Q2_K", "IQ3_S"])
        iq3 = res["quants"][1]
        self.assertEqual((iq3["shards"], iq3["size_bytes"]), (2, len(SHARD1) + len(SHARD2)))
        self.assertIsNone(iq3["state"])
        with self.assertRaisesRegex(ValueError, "not found"):
            asyncio.run(model_library.lookup("someone/missing"))

    def test_download_links_hf_cache_and_switch_uses_model_flags(self) -> None:
        self._download("IQ3_S", "--temp-flag 1")
        repo_dir = docker_control._repo_cache_dir(self.models, REPO)
        self.assertEqual((repo_dir / "refs" / "main").read_text(), REV)
        link = repo_dir / "snapshots" / REV / "IQ3_S" / "Qwen4-35B-A3B-Uncensored-IQ3_S-00001-of-00002.gguf"
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.read_bytes(), SHARD1)
        row = self._row("IQ3_S")
        self.assertEqual((row["state"], row["extra_args"]), ("ready", "--temp-flag 1"))

        res = asyncio.run(model_library.switch(REPO, "IQ3_S"))
        settings = res["settings"]
        self.assertEqual(settings["MODEL_REPO"], REPO)
        self.assertEqual(settings["LLAMA_EXTRA_ARGS"], "--temp-flag 1")
        self.assertEqual(settings["MODEL_FILE"], link.relative_to(self.models).as_posix())

        back = asyncio.run(model_library.switch("unsloth/Qwen4-35B-A3B-GGUF", "UD-Q3_K_XL"))
        self.assertEqual(back["settings"]["LLAMA_EXTRA_ARGS"], "--load-mode mmap --spec-type draft-mtp")
        self.assertEqual(back["settings"]["MODEL_FILE"], "")

    def test_partial_resume_and_errors(self) -> None:
        self.hub.status_override = 500
        self._download("IQ3_S")
        row = self._row("IQ3_S")
        self.assertEqual(row["state"], "partial")
        self.assertIn("HTTP 500", row["error"])
        with self.assertRaisesRegex(ValueError, "download first"):
            asyncio.run(model_library.switch(REPO, "IQ3_S"))

        blobs = docker_control._repo_cache_dir(self.models, REPO) / "blobs"
        (blobs / f"{_oid(SHARD1)}.incomplete").write_bytes(SHARD1[:1000])
        model_library._job = None
        row = self._row("IQ3_S")
        self.assertEqual((row["state"], row["done_bytes"]), ("partial", 1000))

        self.hub.status_override = None
        self._download("IQ3_S")
        self.assertEqual(self.hub.ranges[0], "bytes=1000-")
        self.assertEqual(self._row("IQ3_S")["state"], "ready")
        self.assertEqual(json.loads(model_library.PROFILES_FILE.read_text())[REPO.lower()].get("pending"), None)

    def test_short_network_failures_are_retried(self) -> None:
        self.hub.failures = [503, httpx.ConnectError("no route")]
        self._download("Q2_K")
        self.assertEqual(self._row("Q2_K")["state"], "ready")
        self.assertEqual(model_library._job.done, len(SMALL))

    def test_a_damaged_file_is_refused_and_can_be_downloaded_again(self) -> None:
        path = "Qwen4-35B-A3B-Uncensored-Q2_K.gguf"
        self.hub.damaged = {path}
        self._download("Q2_K")
        row = self._row("Q2_K")
        self.assertEqual((row["state"], row["done_bytes"]), ("partial", 0))
        self.assertIn("damaged", row["error"])
        self.hub.damaged = set()
        self._download("Q2_K")
        self.assertEqual(self._row("Q2_K")["state"], "ready")

    def test_a_damaged_part_from_before_is_noticed(self) -> None:
        blobs = docker_control._repo_cache_dir(self.models, REPO) / "blobs"
        blobs.mkdir(parents=True)
        (blobs / f"{_oid(SMALL)}.incomplete").write_bytes(b"X" * 100)
        self._download("Q2_K")
        self.assertIn("damaged", self._row("Q2_K")["error"])

    def test_small_files_use_the_git_checksum(self) -> None:
        oid = hashlib.sha1(b"blob %d\0" % len(SMALL) + SMALL).hexdigest()
        checksum = model_library._new_checksum(oid, len(SMALL))
        checksum.update(SMALL)
        self.assertEqual(checksum.hexdigest(), oid)

    def test_several_models_in_one_folder_stay_apart(self) -> None:
        self.hub.tree = [
            {**TREE[5], "path": "gguf/Qwen4-35B-A3B-Uncensored-Q2_K.gguf"},
            {**TREE[4], "path": "gguf/Qwen4-35B-A3B-Uncensored-Q4_K_M.gguf"},
        ]
        extra = {"gguf/Qwen4-35B-A3B-Uncensored-Q2_K.gguf": SMALL, "gguf/Qwen4-35B-A3B-Uncensored-Q4_K_M.gguf": SHARD2}
        with mock.patch.dict(BLOBS, extra):
            info = asyncio.run(model_library.lookup(REPO))
            self.assertEqual({q["id"]: q["shards"] for q in info["quants"]}, {"Q2_K": 1, "Q4_K_M": 1})
            self._download("Q2_K")
            self._download("Q4_K_M")
        self.assertIn("Q4_K_M.gguf", model_library.model_file_for(REPO, "Q4_K_M"))
        asyncio.run(model_library.delete_quant(REPO, "Q2_K"))
        self.assertEqual(self._row("Q4_K_M")["state"], "ready")
        self.assertEqual(model_library.model_file_for(REPO, "Q2_K"), "")
        asyncio.run(model_library.delete_quant(REPO, "Q4_K_M"))
        self.assertFalse(docker_control._repo_cache_dir(self.models, REPO).exists())

    def test_quant_names_from_folders(self) -> None:
        for path, quant in (
            ("UD-Q4_K_XL/Model-UD-Q4_K_XL-00001-of-00002.gguf", "UD-Q4_K_XL"),
            ("BF16/Model-BF16-00001-of-00002.gguf", "BF16"),
            ("Q8_0/model.gguf", "Q8_0"),
            ("gguf/Model-Q8_0.gguf", "Q8_0"),
            ("small/Model-Q8_0.gguf", "small-Q8_0"),
            ("Model-UD-IQ2_XXS.gguf", "UD-IQ2_XXS"),
        ):
            with self.subTest(path=path):
                self.assertEqual(docker_control._tree_entry_quant_id(path, "owner/Model-GGUF"), quant)

    def test_disk_check_and_queue(self) -> None:
        with mock.patch.object(model_library, "_disk_free", return_value=10):
            with self.assertRaisesRegex(ValueError, "Not enough disk"):
                asyncio.run(model_library.start_download(REPO, "IQ3_S"))

        async def queued():
            await model_library.start_download(REPO, "IQ3_S")
            await model_library.start_download(REPO, "Q2_K")
            states = {r["quant"]: r["state"] for r in model_library.library_rows(docker_control.get_models_catalog())}
            self.assertEqual((states["IQ3_S"], states["Q2_K"]), ("downloading", "queued"))
            first = model_library._job
            await first.task
            self.assertIsNot(model_library._job, first)
            await model_library._job.task

        asyncio.run(queued())
        self.assertEqual((self._row("IQ3_S")["state"], self._row("Q2_K")["state"]), ("ready", "ready"))

    def test_download_speed(self) -> None:
        mb = 1 << 20
        job = model_library._Job(REPO, "IQ3_S", REV, [{"path": "a.gguf", "oid": "a" * 64, "size": 1000 * mb}])
        clock = mock.Mock(return_value=100.0)
        with mock.patch.object(model_library.time, "monotonic", clock):
            self.assertEqual(job.speed(), 0.0)
            job.skip(400 * mb)
            self.assertEqual(job.speed(), 0.0)
            for _ in range(20):
                clock.return_value += 1.0
                job.done += 10 * mb
                job.tick()
            self.assertAlmostEqual(job.speed(), 10 * mb)
            clock.return_value += 5.0
            self.assertLess(job.speed(), 10 * mb)
            clock.return_value += 15.0
            self.assertEqual(job.speed(), 0.0)
            job.tick()
            job.skip(300 * mb)
            self.assertEqual(job.speed(), 0.0)

    def test_rows_report_download_speed(self) -> None:
        async def go():
            with mock.patch.object(model_library._Job, "speed", return_value=1000.0):
                await model_library.start_download(REPO, "IQ3_S")
                row = self._row("IQ3_S")
                self.assertEqual((row["state"], row["speed_bps"], row["eta_seconds"]), ("downloading", 1000.0, 4))
                await model_library._job.task
                await model_library.start_download(REPO, model_library.VISION)
                vision = self._row("IQ3_S")["vision"]
                self.assertEqual((vision["state"], vision["speed_bps"]), ("downloading", 1000.0))
                await model_library._job.task

        asyncio.run(go())
        self.assertEqual(self._row("IQ3_S")["speed_bps"], 0.0)

    def test_pause_queued_and_delete_while_downloading(self) -> None:
        async def go():
            await model_library.start_download(REPO, "IQ3_S")
            await model_library.start_download(REPO, "Q2_K")
            await model_library.pause_download(REPO, "Q2_K")
            self.assertFalse(model_library._queue)
            self.assertEqual(self._row("Q2_K")["state"], "partial")
            await model_library.delete_quant(REPO, "IQ3_S")
            self.assertFalse(model_library._job.running)

        asyncio.run(go())
        quants = {r["quant"] for r in model_library.library_rows(docker_control.get_models_catalog())}
        self.assertNotIn("IQ3_S", quants)
        self.assertIn("Q2_K", quants)

    def test_delete_quant_keeps_other_quants_and_refuses_active(self) -> None:
        self._download("IQ3_S")
        self._download("Q2_K")
        repo_dir = docker_control._repo_cache_dir(self.models, REPO)
        asyncio.run(model_library.delete_quant(REPO, "IQ3_S"))
        self.assertFalse((repo_dir / "blobs" / _oid(SHARD1)).exists())
        self.assertTrue((repo_dir / "blobs" / _oid(SMALL)).exists())
        quants = {r["quant"] for r in model_library.library_rows(docker_control.get_models_catalog())}
        self.assertNotIn("IQ3_S", quants)
        self.assertIn("Q2_K", quants)

        asyncio.run(model_library.delete_quant(REPO, "Q2_K"))
        self.assertFalse(repo_dir.exists())

        with self.assertRaisesRegex(ValueError, "active model"):
            asyncio.run(model_library.delete_quant("unsloth/Qwen4-35B-A3B-GGUF", "UD-Q3_K_XL"))

    def test_images_switch_downloads_the_vision_file_and_sets_it_for_the_active_model(self) -> None:
        self._download("Q2_K")
        self.assertEqual(self._row("Q2_K")["vision"], {"enabled": False, "auto": False, "state": None, "percent": None, "speed_bps": 0.0, "error": None})

        async def turn_on():
            await model_library.set_vision(REPO, True)
            await model_library._job.task

        asyncio.run(turn_on())
        rows = model_library.library_rows(docker_control.get_models_catalog())
        self.assertNotIn("mmproj", {r["quant"] for r in rows})
        self.assertEqual(self._row("Q2_K")["vision"], {"enabled": True, "auto": False, "state": "ready", "percent": None, "speed_bps": 0.0, "error": None})
        self.assertEqual(docker_control.read_env_settings()["MMPROJ_FILE"], "")

        settings = asyncio.run(model_library.switch(REPO, "Q2_K"))["settings"]
        self.assertTrue(settings["MMPROJ_FILE"].endswith(f"snapshots/{REV}/mmproj-F16.gguf"))
        self.assertTrue((self.models / settings["MMPROJ_FILE"]).is_file())

        asyncio.run(model_library.set_vision(REPO, False))
        self.assertEqual(docker_control.read_env_settings()["MMPROJ_FILE"], "")
        asyncio.run(model_library.set_vision(REPO, True))
        self.assertEqual(docker_control.read_env_settings()["MMPROJ_FILE"], settings["MMPROJ_FILE"])

        back = asyncio.run(model_library.switch("unsloth/Qwen4-35B-A3B-GGUF", "UD-Q3_K_XL"))
        self.assertEqual(back["settings"]["MMPROJ_FILE"], "")
        asyncio.run(model_library.delete_quant(REPO, "Q2_K"))
        self.assertFalse(docker_control._repo_cache_dir(self.models, REPO).exists())
        self.assertFalse(model_library.get_profile(REPO).get("vision"))

    def test_flags_endpoint_updates_env_only_for_active_model(self) -> None:
        client = TestClient(app, base_url="http://127.0.0.1")
        res = client.post("/api/models/flags", json={"repo": REPO, "extra_args": "--foo 1"})
        self.assertEqual(res.status_code, 200)
        self.assertFalse(res.json()["active"])
        self.assertIn("--spec-type", docker_control.read_env_settings()["LLAMA_EXTRA_ARGS"])

        res = client.post("/api/models/flags", json={"repo": "unsloth/Qwen4-35B-A3B-GGUF", "extra_args": ""})
        self.assertTrue(res.json()["active"])
        self.assertEqual(docker_control.read_env_settings()["LLAMA_EXTRA_ARGS"], "")

        bad = client.post("/api/models/flags", json={"repo": REPO, "extra_args": "--x; rm -rf /"})
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(client.get("/api/models/lookup", params={"ref": "nope"}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
