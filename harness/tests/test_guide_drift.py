import re
import sys
import unittest
from html.parser import HTMLParser
from pathlib import Path

HARNESS_DIR = Path(__file__).resolve().parents[1]
REPO_DIR = HARNESS_DIR.parent
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

from app import harness_help, harness_settings, tools
from app.config import PRESETS, TOOL_GROUPS

INDEX_HTML = HARNESS_DIR / "app" / "static" / "index.html"
COMPOSE = REPO_DIR / "docker-compose.yml"
ENV_EXAMPLE = REPO_DIR / ".env.example"

BUTTON_IDS = (
    "btn-new-chat",
    "nav-chat",
    "nav-sandbox",
    "nav-tm",
    "nav-compare",
    "btn-quit-harness",
    "btn-export",
    "btn-toggle-drawer",
    "btn-send",
    "btn-stop",
    "btn-open-compact",
    "btn-banner-logs",
    "btn-exfil-disable-web",
    "tab-btn-model",
    "tab-btn-controls",
    "tab-btn-workbench",
    "tab-btn-workspace",
    "btn-add-model",
    "btn-copy-api-key",
    "btn-model-lookup",
    "btn-model-download",
    "btn-model-delete",
    "btn-compare-run",
    "btn-compare-add",
    "compare-repeats-label",
    "btn-preset-reset",
    "btn-preset-save",
    "btn-preset-delete",
    "settings-modal-title",
    "btn-ctx-max-fit",
    "btn-settings-save",
    "btn-settings-save-restart",
    "btn-sb-whitelist-add",
    "btn-sb-prune-stale",
    "btn-hm-apply-merge",
    "btn-hm-send-conflict",
    "btn-bulk-model-picks",
    "btn-bulk-all-preserve",
    "btn-bulk-all-standard",
    "btn-compact-preview",
    "btn-compact-apply",
    "btn-tm-grouped",
    "btn-tm-allpids",
    "btn-tm-autorefresh",
    "btn-tm-refresh",
)

LABEL_SCOPES = ("tab-panel-controls", "settings-modal")
LABEL_CLASSES = {"label", "group-title"}
SKIP_TEXT_CLASSES = {"muted", "count"}
UNDOCUMENTED_FLAGS = {"-hf", "-m", "--alias", "--host", "--port"}
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr", "path"}


class Node:
    def __init__(self, tag: str, attrs: dict[str, str], parent: "Node | None") -> None:
        self.tag = tag
        self.attrs = attrs
        self.parent = parent
        self.children: list["Node | str"] = []

    @property
    def classes(self) -> set[str]:
        return set((self.attrs.get("class") or "").split())

    def text(self) -> str:
        parts: list[str] = []
        for child in self.children:
            if isinstance(child, str):
                parts.append(child)
            elif child.tag != "svg" and not (child.classes & SKIP_TEXT_CLASSES):
                parts.append(child.text())
        return " ".join(" ".join(parts).split())

    def walk(self):
        for child in self.children:
            if isinstance(child, Node):
                yield child
                yield from child.walk()


class TreeBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.root = Node("root", {}, None)
        self.current = self.root
        self.by_id: dict[str, Node] = {}

    def handle_starttag(self, tag, attrs):
        node = Node(tag, {k: v or "" for k, v in attrs}, self.current)
        self.current.children.append(node)
        if node.attrs.get("id"):
            self.by_id[node.attrs["id"]] = node
        if tag not in VOID_TAGS:
            self.current = node

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID_TAGS:
            self.current = self.current.parent or self.root

    def handle_endtag(self, tag):
        node = self.current
        while node is not self.root and node.tag != tag:
            node = node.parent
        if node is not self.root:
            self.current = node.parent or self.root

    def handle_data(self, data):
        if data.strip():
            self.current.children.append(data)


def parse_index() -> TreeBuilder:
    builder = TreeBuilder()
    builder.feed(INDEX_HTML.read_text(encoding="utf-8"))
    return builder


def field_labels(tree: TreeBuilder) -> set[str]:
    labels: set[str] = set()
    for scope_id in LABEL_SCOPES:
        for node in tree.by_id[scope_id].walk():
            if node.classes & LABEL_CLASSES or node.tag == "summary":
                labels.add(node.text())
            elif node.tag == "label" and "switch-row" in node.classes:
                first = next((c for c in node.children if isinstance(c, Node) and c.tag == "span"), None)
                if first is not None:
                    labels.add(first.text())
    return {re.sub(r"\s*\(.*?\)\s*", " ", label).strip() for label in labels if label}


def mentions(guide_lower: str, label: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(label.lower())}(?![\w-])", guide_lower) is not None


def guide_text() -> str:
    return harness_help.GUIDE_PATH.read_text(encoding="utf-8")


def section(slug: str) -> str:
    return next(s["body"] for s in harness_help.load_sections() if s["slug"] == slug)


def compose_flags() -> set[str]:
    text = COMPOSE.read_text(encoding="utf-8")
    block = text[text.index("exec /app/llama-server") : text.index("$$LLAMA_EXTRA_ARGS")]
    return set(re.findall(r"(?<![\w$-])(--?[a-z][a-z0-9-]*)", block))


def env_example_value(key: str) -> str:
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


class GuideMatchesUiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tree = parse_index()
        self.guide = guide_text().lower()

    def test_button_labels_are_in_guide(self) -> None:
        missing = []
        for element_id in BUTTON_IDS:
            self.assertIn(element_id, self.tree.by_id, f"#{element_id} is gone from index.html; update BUTTON_IDS")
            label = self.tree.by_id[element_id].text()
            self.assertTrue(label, f"#{element_id} has no visible text")
            if not mentions(self.guide, label):
                missing.append(f"#{element_id} '{label}'")
        self.assertEqual(missing, [], "Buttons whose label isn't in harness-guide.md")

    def test_parameter_and_settings_labels_are_in_guide(self) -> None:
        labels = field_labels(self.tree)
        self.assertIn("Temperature", labels)
        self.assertIn("Context size", labels)
        missing = sorted(label for label in labels if not mentions(self.guide, label))
        self.assertEqual(missing, [], "Parameters or Settings labels that aren't in harness-guide.md")


class GuideMatchesCodeTests(unittest.TestCase):
    def test_every_preset_name_is_in_presets_section(self) -> None:
        body = section("presets")
        for preset in PRESETS.values():
            self.assertIn(preset["name"], body)

    def test_preset_label_is_the_preset_name(self) -> None:
        for preset in PRESETS.values():
            self.assertEqual(harness_settings.preset_label(preset), preset["name"])

    def test_every_tool_group_is_in_tools_section(self) -> None:
        body = section("tools")
        for group in TOOL_GROUPS:
            self.assertIn(group["name"], body)
            for schema in tools.get_enabled_tool_schemas([group["id"]]):
                name = schema["function"]["name"]
                prefix = name.split("_")[0] + "_*"
                self.assertTrue(f"`{name}`" in body or f"`{prefix}`" in body, name)

    def test_every_status_part_is_in_tools_section(self) -> None:
        body = section("tools")
        for part in harness_help.PARTS:
            self.assertIn(f"`{part}`", body)

    def test_every_change_settings_name_has_a_word_in_guide(self) -> None:
        guide = guide_text().lower()
        for name, (_, label, *_rest) in harness_settings.NUMBERS.items():
            self.assertIn(label.lower(), guide, name)

    def test_server_flags_match_docker_compose(self) -> None:
        body = section("sampling")
        flags_line = next(line for line in body.splitlines() if line.startswith("Server flags"))
        documented = set(re.findall(r"`(--?[a-z][a-z0-9-]*)", flags_line))
        documented |= set(re.findall(r" (--?[a-z][a-z0-9-]*) ", flags_line))
        actual = compose_flags() - UNDOCUMENTED_FLAGS
        self.assertEqual(sorted(actual - documented), [], "Flags in docker-compose.yml missing from the guide")
        self.assertEqual(sorted(documented - compose_flags()), [], "Flags in the guide that docker-compose.yml no longer passes")

    def test_extra_args_match_env_example(self) -> None:
        body = section("sampling")
        line = next(line for line in body.splitlines() if "`.env.example`" in line)
        documented = set(re.findall(r"(--[a-z][a-z0-9-]*)", line))
        actual = set(re.findall(r"(--[a-z][a-z0-9-]*)", env_example_value("LLAMA_EXTRA_ARGS")))
        self.assertEqual(documented, actual)

    def test_guide_holds_no_current_defaults(self) -> None:
        guide = guide_text()
        for key in ("CTX_SIZE", "VRAM_FIT_TARGET_MIB"):
            value = env_example_value(key)
            self.assertTrue(value, key)
            self.assertNotRegex(guide, rf"\b{re.escape(value)}\b", f"{key} default is written in the guide")
        for preset in PRESETS.values():
            self.assertNotIn(f"temperature {preset['temperature']}", guide.lower().split("## qwen")[0])


if __name__ == "__main__":
    unittest.main()
