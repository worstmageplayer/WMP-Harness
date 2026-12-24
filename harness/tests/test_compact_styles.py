import re
import unittest
from pathlib import Path

STATIC_DIR = Path(__file__).resolve().parents[1] / "app" / "static"
CSS = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
HTML = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
JS = "\n".join(path.read_text(encoding="utf-8") for path in (STATIC_DIR / "app.js", *sorted((STATIC_DIR / "js").glob("*.js"))))


def js_keys(name):
    body = re.search(rf"^(?:export )?const {name} = [\[{{](.*?)^[\]}}];", JS, re.S | re.M).group(1)
    return re.findall(r'key: "(\w+)"', body) or re.findall(r"^  (\w+):", body, re.M)


class CompactStylesTests(unittest.TestCase):
    def assert_styled(self, name):
        found = re.search(rf"\.{re.escape(name)}(?![\w-])", CSS)
        self.assertTrue(found, f".{name} has no rule in styles.css")

    def test_every_compact_class_has_a_rule(self):
        used = set(re.findall(r"(?<![\w-])cx-[a-z-]*[a-z]", HTML + JS))
        self.assertGreater(len(used), 20)
        for name in sorted(used):
            with self.subTest(name=name):
                self.assert_styled(name)

    def test_every_level_and_context_part_has_a_color(self):
        for level in js_keys("COMPACT_LEVEL_LABELS"):
            with self.subTest(level=level):
                self.assert_styled(f"lv-{level}")
        for part in js_keys("COMPACT_BREAKDOWN_META"):
            with self.subTest(part=part):
                self.assert_styled(f"ctx-{part}")

    def test_every_merge_window_class_has_a_rule(self):
        used = set(re.findall(r"(?<![\w-])mg-[a-z-]*[a-z]", HTML + JS))
        self.assertGreater(len(used), 20)
        for name in sorted(used):
            with self.subTest(name=name):
                self.assert_styled(name)


if __name__ == "__main__":
    unittest.main()
