import re
import unittest
from pathlib import Path

STATIC_DIR = Path(__file__).resolve().parents[1] / "app" / "static"
CSS = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
HTML = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
MIN_CONTRAST = 4.5


def luminance(color):
    channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    low, high = sorted((luminance(a), luminance(b)))
    return (high + 0.05) / (low + 0.05)


class CodeBlockColorTests(unittest.TestCase):
    def test_colors_do_not_depend_on_a_remote_stylesheet(self):
        sheets = re.findall(r'<link rel="stylesheet" href="([^"]+)"', HTML)
        self.assertEqual(sheets, ["/static/styles.css"])
        rule = re.search(r"^\.code-block-wrap \{([^}]*)\}", CSS, re.M).group(1)
        self.assertRegex(rule, r"(?<![\w-])color: var\(--code-text\)")

    def test_page_works_offline(self):
        scripts = re.findall(r'<script src="([^"]+)"', HTML)
        self.assertEqual(scripts, ["/static/vendor/marked.min.js", "/static/vendor/highlight.min.js", "/static/app.js"])
        for script in scripts:
            self.assertTrue((STATIC_DIR / script.removeprefix("/static/")).is_file(), script)
        self.assertNotIn("://", "".join(re.findall(r'(?:src|href)="([^"]+)"', HTML)))

    def test_code_text_is_readable_in_both_themes(self):
        backgrounds = re.findall(r"--code-bg: (#[0-9a-f]{6});", CSS)
        self.assertEqual(len(backgrounds), 2)
        for text in re.findall(r"--code-text: (#[0-9a-f]{6});", CSS):
            for background in backgrounds:
                self.assertGreaterEqual(contrast(text, background), MIN_CONTRAST)
        rules = re.findall(r"^(\.hljs-[^{]+)\{([^}]*)\}", CSS, re.M)
        self.assertTrue(rules)
        for selector, body in rules:
            color = re.search(r"(?<![\w-])color: (#[0-9a-f]{6});", body)
            if not color:
                continue
            own = re.search(r"background: (#[0-9a-f]{6});", body)
            for background in [own.group(1)] if own else backgrounds:
                with self.subTest(selector=selector.strip(), background=background):
                    self.assertGreaterEqual(contrast(color.group(1), background), MIN_CONTRAST)


if __name__ == "__main__":
    unittest.main()
