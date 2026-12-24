import re
import unittest
from pathlib import Path

STATIC_DIR = Path(__file__).resolve().parents[1] / "app" / "static"
STYLES = STATIC_DIR / "styles.css"
SCRIPTS = (STATIC_DIR / "app.js", *sorted((STATIC_DIR / "js").glob("*.js")), STATIC_DIR / "index.html")

GLOBAL_BLOCK = "*:not([data-motion]), *:not([data-motion])::before, *:not([data-motion])::after"

ALLOWED_MOTION = {"countdown"}
ALLOWED_KEYFRAMES = {"countdown"}
ALLOWED_SELECTORS = {
    GLOBAL_BLOCK,
    '.btn-confirm[data-motion="countdown"]::before',
}

MOTION_DECL = re.compile(r"(?<![\w-])(transition|animation)(-[a-z-]+)?\s*:")
SCRIPT_MOTION = re.compile(
    r"\.animate\(|style\.(transition|animation)|behavior:\s*[\"']smooth[\"']|scroll-behavior\s*:\s*smooth"
)


def css_text():
    return re.sub(r"/\*.*?\*/", "", STYLES.read_text(encoding="utf-8"), flags=re.S)


def enclosing_selector(css, pos):
    end = css.rfind("{", 0, pos)
    start = max(css.rfind("}", 0, end), css.rfind("{", 0, end)) + 1
    return " ".join(css[start:end].split())


class MotionAllowlistTests(unittest.TestCase):
    def test_global_block_present(self):
        self.assertIn(
            GLOBAL_BLOCK + " { transition: none !important; animation: none !important; }",
            css_text(),
        )

    def test_css_motion_only_in_allowed_rules(self):
        css = css_text()
        found = {enclosing_selector(css, m.start()) for m in MOTION_DECL.finditer(css)}
        self.assertEqual(sorted(found - ALLOWED_SELECTORS), [], "Animations or transitions the user didn't ask for")
        self.assertNotRegex(css, r"scroll-behavior\s*:\s*smooth")

    def test_keyframes_allowed(self):
        names = set(re.findall(r"@keyframes\s+([\w-]+)", css_text()))
        self.assertEqual(sorted(names - ALLOWED_KEYFRAMES), [], "Keyframes the user didn't ask for")

    def test_data_motion_values_allowed(self):
        values = set(re.findall(r"data-motion=\\?[\"']([\w-]+)", css_text()))
        for path in SCRIPTS:
            text = path.read_text(encoding="utf-8")
            values |= set(re.findall(r"data-motion=\\?[\"']([\w-]+)", text))
            values |= set(re.findall(r"dataset\.motion\s*=\s*[\"']([\w-]+)", text))
        self.assertEqual(sorted(values - ALLOWED_MOTION), [], "data-motion names the user didn't ask for")

    def test_no_script_motion(self):
        for path in SCRIPTS:
            hits = [m.group(0) for m in SCRIPT_MOTION.finditer(path.read_text(encoding="utf-8"))]
            self.assertEqual(hits, [], f"Motion added from script in {path.name}")


if __name__ == "__main__":
    unittest.main()
