import re
import unittest
from pathlib import Path

STATIC_DIR = Path(__file__).resolve().parents[1] / "app" / "static"
ENTRY = STATIC_DIR / "app.js"
FILES = {path: path.read_text(encoding="utf-8") for path in (ENTRY, *sorted((STATIC_DIR / "js").glob("*.js")))}
IMPORT = re.compile(r'^import \{([^}]*)\} from "([^"]+)";', re.M)
EXPORT = re.compile(r"^export (?:async )?(?:function\*?|const|let|class) ([$\w]+)", re.M)


def imports(path: Path) -> list[tuple[Path, list[str]]]:
    found = IMPORT.findall(FILES[path])
    return [((path.parent / target).resolve(), re.findall(r"[$\w]+", names)) for names, target in found]


class PageFileTests(unittest.TestCase):
    def test_every_import_exists(self) -> None:
        for path in FILES:
            self.assertEqual(len(imports(path)), len(re.findall(r"^import\b", FILES[path], re.M)))
            for target, names in imports(path):
                with self.subTest(f"{path.name} from {target.name}"):
                    self.assertEqual(set(names) - set(EXPORT.findall(FILES[target])), set())

    def test_every_file_and_export_is_used(self) -> None:
        used = {(target, name) for path in FILES for target, names in imports(path) for name in names}
        exported = {(path, name) for path, text in FILES.items() for name in EXPORT.findall(text)}
        self.assertEqual({(path.name, name) for path, name in exported - used}, set())
        self.assertEqual(set(FILES) - {target for target, _ in used}, {ENTRY})


if __name__ == "__main__":
    unittest.main()
