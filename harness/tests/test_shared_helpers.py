import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HARNESS_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HARNESS_DIR))

from app import atomic_files, speed


class AtomicFileTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix="wmp_atomic_")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / "new" / "settings.json"

    def test_writes_a_private_file(self) -> None:
        atomic_files.write_json(self.path, {"name": "é"})
        self.assertEqual(self.path.read_text(encoding="utf-8"), '{\n  "name": "é"\n}\n')
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_a_failed_write_keeps_the_old_file(self) -> None:
        atomic_files.write_text(self.path, "old")
        with mock.patch.object(atomic_files.os, "fsync", side_effect=OSError("disk full")), self.assertRaises(OSError):
            atomic_files.write_text(self.path, "new")
        self.assertEqual(self.path.read_text(encoding="utf-8"), "old")
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["settings.json"])


class SpeedMeterTests(unittest.TestCase):
    def test_measures_the_last_seconds_and_starts_over_when_the_total_drops(self) -> None:
        clock = mock.Mock(return_value=0.0)
        meter = speed.SpeedMeter()
        with mock.patch.object(speed.time, "monotonic", clock):
            meter.add(0)
            self.assertEqual(meter.rate(100), 0.0)
            clock.return_value = 10.0
            self.assertEqual(meter.rate(1000), 100.0)
            meter.add(1000)
            clock.return_value = 20.0
            self.assertEqual(meter.rate(3000), 200.0)
            meter.add(10)
            self.assertEqual(meter.rate(10), 0.0)


class FixedVersionTests(unittest.TestCase):
    def test_packages_and_images_have_exact_versions(self) -> None:
        lines = (HARNESS_DIR / "requirements.txt").read_text(encoding="utf-8").split()
        self.assertEqual([line for line in lines if not re.fullmatch(r"[\w.-]+(\[\w+\])?==[\d.]+", line)], [])
        compose = (HARNESS_DIR.parent / "docker-compose.yml").read_text(encoding="utf-8")
        dockerfile = (HARNESS_DIR / "Dockerfile").read_text(encoding="utf-8")
        images = re.findall(r"^\s*image: (ghcr\S+)", compose, re.M) + re.findall(r"^FROM (\S+)", dockerfile, re.M)
        self.assertEqual(len(images), 2)
        for image in images:
            self.assertRegex(image, r"@sha256:[0-9a-f]{64}$")


if __name__ == "__main__":
    unittest.main()
