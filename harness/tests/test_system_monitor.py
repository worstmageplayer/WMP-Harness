import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HARNESS_DIR = Path(__file__).resolve().parents[1]
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from app import system_monitor


def _fake_sysfs(root: Path, cores: list[tuple[int, int]], atom: str | None = None, capacity: list[int] | None = None) -> Path:
    cpu_dir = root / "system" / "cpu"
    for cpu, core_id in enumerate(cores):
        topo = cpu_dir / f"cpu{cpu}" / "topology"
        topo.mkdir(parents=True)
        (topo / "core_id").write_text(f"{core_id[1]}\n")
        (topo / "physical_package_id").write_text(f"{core_id[0]}\n")
        if capacity:
            (cpu_dir / f"cpu{cpu}" / "cpu_capacity").write_text(f"{capacity[cpu]}\n")
    if atom:
        (root / "cpu_atom").mkdir(parents=True)
        (root / "cpu_atom" / "cpus").write_text(atom + "\n")
    return cpu_dir


class CpuLayoutTests(unittest.TestCase):
    def test_intel_hybrid_groups_threads_and_marks_efficiency_cores(self):
        cores = [(0, c // 2 * 4) for c in range(12)] + [(0, 40 + c) for c in range(8)]
        with tempfile.TemporaryDirectory() as tmp:
            sysfs = _fake_sysfs(Path(tmp), cores, atom="12-19")
            layout = system_monitor._build_cpu_layout(20, sysfs)
        self.assertEqual([c["type"] for c in layout], ["p"] * 6 + ["e"] * 8)
        self.assertEqual(layout[0]["threads"], [0, 1])
        self.assertEqual(layout[-1]["threads"], [19])
        self.assertEqual(sum(len(c["threads"]) for c in layout), 20)

    def test_smt_cpu_without_core_types_is_all_performance(self):
        cores = [(0, c % 8) for c in range(16)]
        with tempfile.TemporaryDirectory() as tmp:
            sysfs = _fake_sysfs(Path(tmp), cores)
            layout = system_monitor._build_cpu_layout(16, sysfs)
        self.assertEqual(len(layout), 8)
        self.assertEqual({c["type"] for c in layout}, {"p"})
        self.assertEqual(layout[0]["threads"], [0, 8])

    def test_arm_capacity_marks_little_cores(self):
        cores = [(0, c) for c in range(8)]
        with tempfile.TemporaryDirectory() as tmp:
            sysfs = _fake_sysfs(Path(tmp), cores, capacity=[400] * 4 + [1024] * 4)
            layout = system_monitor._build_cpu_layout(8, sysfs)
        self.assertEqual([c["type"] for c in layout], ["p"] * 4 + ["e"] * 4)
        self.assertEqual(layout[0]["threads"], [4])

    def test_missing_sysfs_falls_back_to_one_core_per_thread(self):
        with tempfile.TemporaryDirectory() as tmp:
            layout = system_monitor._build_cpu_layout(4, Path(tmp) / "system" / "cpu")
        self.assertEqual([c["threads"] for c in layout], [[0], [1], [2], [3]])


class MemorySplitTests(unittest.TestCase):
    def test_private_excludes_shared_file_pages(self):
        mib = 1024 * 1024
        info = SimpleNamespace(rss=22_000 * mib, shared=21_500 * mib)
        self.assertEqual(system_monitor._private_and_shared_mib(info), (500.0, 21500.0))

    def test_shared_never_exceeds_rss(self):
        mib = 1024 * 1024
        info = SimpleNamespace(rss=10 * mib, shared=12 * mib)
        self.assertEqual(system_monitor._private_and_shared_mib(info), (0.0, 10.0))

    def test_model_process_name(self):
        self.assertTrue(system_monitor._is_model_process("llama-server"))
        self.assertFalse(system_monitor._is_model_process("chrome"))


class GpuTests(unittest.TestCase):
    def _gpu(self, stdout: str) -> dict:
        done = subprocess.CompletedProcess([], 0, stdout=stdout, stderr="")
        with mock.patch.object(system_monitor.subprocess, "run", return_value=done):
            return system_monitor._query_gpu_sync()

    def test_several_cards_are_added_up(self):
        gpu = self._gpu("RTX 4090, 80, 1000, 24000, 60, 200, 450, 450\nRTX 3060, 20, 500, 12000, 70, 50, [N/A], 170\n")
        self.assertEqual((gpu["count"], gpu["name"]), (2, "RTX 4090 + RTX 3060"))
        self.assertEqual((gpu["vram_used_mib"], gpu["vram_total_mib"]), (1500.0, 36000.0))
        self.assertEqual((gpu["gpu_util_pct"], gpu["temp_c"]), (50.0, 70.0))
        self.assertEqual((gpu["power_w"], gpu["power_limit_w"]), (250.0, 620.0))

    def test_equal_cards_are_counted(self):
        gpu = self._gpu("RTX 3090, 1, 1, 24000, 40, 20, 350\nRTX 3090, 1, 1, 24000, 40, 20, 350\n")
        self.assertEqual(gpu["name"], "2 × RTX 3090")

    def test_unreadable_answer_means_no_card(self):
        self.assertFalse(self._gpu("something else\n")["available"])


if __name__ == "__main__":
    unittest.main()
