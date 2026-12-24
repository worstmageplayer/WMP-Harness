import re
import unittest
from pathlib import Path

STATIC_DIR = Path(__file__).resolve().parents[1] / "app" / "static"
CSS = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
JS = "\n".join(path.read_text(encoding="utf-8") for path in (STATIC_DIR / "app.js", *sorted((STATIC_DIR / "js").glob("*.js"))))


class StatusColorTests(unittest.TestCase):
    def assert_styled(self, selector):
        with self.subTest(selector=selector):
            self.assertTrue(re.search(re.escape(selector) + r"(?![\w-])", CSS), f"{selector} has no rule in styles.css")

    def test_every_bar_severity_has_a_color(self):
        body = re.search(r"function barSeverityClass\(pct\) \{(.*?)^\}", JS, re.S | re.M).group(1)
        names = [n for n in re.findall(r'return "(\w*)"', body) if n]
        self.assertTrue(names)
        for name in names:
            self.assert_styled(f".bar-fill.{name}")

    def test_every_status_badge_has_a_color(self):
        badges = set(re.findall(r'["\'](kernel|risk|test)-badge (\w+)', JS))
        self.assertGreater(len(badges), 5)
        for kind, name in badges:
            self.assert_styled(f".{kind}-badge.{name}")

    def test_every_toast_kind_has_a_color(self):
        kinds = set(re.findall(r'showToast\([^;]*?, "(\w+)"(?:, \d+)?\)', JS)) - {"info"}
        self.assertTrue(kinds)
        for kind in kinds:
            self.assert_styled(f".toast.{kind}")


if __name__ == "__main__":
    unittest.main()
