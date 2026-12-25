import asyncio
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from stat import S_ISREG
from typing import Any
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from . import harness_help, harness_settings, sandbox, web_fetch
from .config import OWN_FILE_PREFIX, WORKSPACE_DIR
from .file_extract import MAX_UPLOAD_BYTES, decode_bytes, extract_text_from_bytes
from .safe_files import read_bytes, write_bytes
from .text_edit import replace_in_file

MAX_LISTED_FILES = 300
_HELP_TOPICS = ", ".join(harness_help.topic_slugs()) or "overview"

_TOOL_SCHEMAS: dict[str, list[dict[str, Any]]] = {
    "harness_settings": [
        {
            "type": "function",
            "function": {
                "name": "get_settings",
                "description": (
                    "Read this chat's settings, the harness settings, the presets, every setting name you can change "
                    "with its allowed values, and the last few changes. Call this before change_settings if unsure."
                ),
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "change_settings",
                "description": (
                    "Change settings when the user asks in plain words, such as 'be more creative', 'turn off web search' "
                    "or 'use the Coding preset for new chats'. Only change what the user asked for. "
                    "Names: preset, thinking, thinking_level, temperature, top_p, top_k, min_p, presence_penalty, max_output, tool_steps, "
                    "system_prompt, tools.<group>, default_preset, auto_titles, idle_stop_minutes, sandbox_add_folder, "
                    "sandbox_remove_folder. To undo, set the old values shown by get_settings."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "changes": {
                            "type": "object",
                            "description": "Setting name to new value, for example {\"temperature\": 0.3, \"tools.web_search\": false}.",
                        },
                        "reason": {
                            "type": "string",
                            "description": "One short sentence on why, in the user's terms.",
                        },
                    },
                    "required": ["changes"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "save_preset",
                "description": "Save this chat's current settings as a named custom preset. The user confirms it on a card.",
                "parameters": {
                    "type": "object",
                    "properties": {"name": {"type": "string", "description": "Short preset name of at most 16 characters, such as 'Coding fast'."}},
                    "required": ["name"],
                },
            },
        },
    ],
    "harness_help": [
        {
            "type": "function",
            "function": {
                "name": "harness_help",
                "description": (
                    "Read the WMP Harness user guide. Call this whenever the user asks about WMP Harness itself: "
                    "its buttons, tabs, settings, presets, tools, context and compaction, models, sandbox, files, "
                    "system monitor, how to start, stop or fix it, llama.cpp sampling settings, or the Qwen model's "
                    "recommended settings. Answer from the guide, not from memory. "
                    f"Topics: {_HELP_TOPICS}."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "topic": {
                            "type": "string",
                            "description": "A topic name from the list, or a few keywords such as 'context size' or 'quant'. Use 'index' to list topics.",
                        }
                    },
                    "required": ["topic"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "harness_status",
                "description": (
                    "Get live WMP Harness state. part='overview' (default): llama-server state, loaded model, quant, "
                    "context size, GPU/RAM use and this chat's preset, parameters and enabled tools. "
                    "part='presets': every preset's values and tools, and the preset for new chats. "
                    "part='system': CPU, RAM, swap, GPU and disk specs. part='models': downloaded models and quants "
                    "with sizes and the estimated max context. part='sandbox': readable folders, repos, workbench "
                    "branches and pending changes. part='all': everything. Use it for questions about current "
                    "settings, hardware or problems."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "part": {
                            "type": "string",
                            "enum": list(harness_help.PARTS),
                            "description": "Which part of the state to return.",
                        }
                    },
                    "required": [],
                },
            },
        },
    ],
    "get_datetime": [
        {
            "type": "function",
            "function": {
                "name": "get_datetime",
                "description": "Get the current date and time in UTC and local timezone.",
                "parameters": {
                    "type": "object",
                    "properties": {},
                    "required": [],
                },
            },
        }
    ],
    "web_search": [
        {
            "type": "function",
            "function": {
                "name": "web_search",
                "description": "Search the web for recent information, documentation, news, or facts.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Search query string.",
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Maximum number of results to return (1-8).",
                            "default": 5,
                        },
                    },
                    "required": ["query"],
                },
            },
        }
    ],
    "fetch_url": [
        {
            "type": "function",
            "function": {
                "name": "fetch_url",
                "description": "Fetch a webpage URL and return its readable text content.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {
                            "type": "string",
                            "description": "The http:// or https:// URL to fetch.",
                        }
                    },
                    "required": ["url"],
                },
            },
        }
    ],
    "run_python": [
        {
            "type": "function",
            "function": {
                "name": "run_python",
                "description": (
                    "Execute a Python 3 script inside ./data/workspace in a kernel-enforced network-isolated sandbox "
                    "(30s timeout) and return stdout/stderr. Useful for math, data processing, and verifying code."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "code": {
                            "type": "string",
                            "description": "Python 3 source code to execute.",
                        }
                    },
                    "required": ["code"],
                },
            },
        }
    ],
    "repo_sandbox": [
        {
            "type": "function",
            "function": {
                "name": "sandbox_list_repos",
                "description": (
                    "Discover git repositories inside user-whitelisted directories and report active workbench clones."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {},
                    "required": [],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "sandbox_setup",
                "description": (
                    "Clone or sync a whitelisted repository into an isolated NVMe workbench (./data/workbench/<repo>/) "
                    "on branch wmp/<task_slug>. Checks for empty repo, detached HEAD, dirty source, and dirty workbench."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "repo_path": {
                            "type": "string",
                            "description": "Absolute path to the whitelisted git repository.",
                        },
                        "task_slug": {
                            "type": "string",
                            "description": "Short kebab-case slug describing the task (creates branch wmp/<slug>).",
                        },
                    },
                    "required": ["repo_path", "task_slug"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "sandbox_list_files",
                "description": (
                    "List files under a whitelisted directory or workbench path (skips .git, node_modules, .venv, and secret files)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "Directory or file path inside a whitelisted dir or workbench.",
                        },
                        "max_depth": {
                            "type": "integer",
                            "description": "Maximum directory traversal depth (1-5).",
                            "default": 2,
                        },
                    },
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "sandbox_read_file",
                "description": (
                    "Read lines from a text file inside a whitelisted directory or workbench (blocks secrets and escaping symlinks)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "Path to file inside a whitelisted directory or workbench.",
                        },
                        "start_line": {
                            "type": "integer",
                            "description": "1-based start line number.",
                            "default": 1,
                        },
                        "end_line": {
                            "type": "integer",
                            "description": "1-based inclusive end line number.",
                            "default": 300,
                        },
                    },
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "sandbox_write_file",
                "description": (
                    "Create or overwrite a text file strictly inside ./data/workbench/<repo>/."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "Target file path inside ./data/workbench/<repo>/ (absolute or relative to workbench).",
                        },
                        "content": {
                            "type": "string",
                            "description": "Full text content to write.",
                        },
                    },
                    "required": ["path", "content"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "sandbox_edit_file",
                "description": (
                    "Replace part of an existing text file inside ./data/workbench/<repo>/ without rewriting the rest. "
                    "Prefer this over sandbox_write_file for changes to a file that already exists."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "File path inside ./data/workbench/<repo>/ (absolute or relative to workbench).",
                        },
                        "old_text": {
                            "type": "string",
                            "description": "Exact text to replace, copied from the file with its indentation. It must match one place only.",
                        },
                        "new_text": {
                            "type": "string",
                            "description": "Text to put in its place. Empty deletes old_text.",
                        },
                        "replace_all": {
                            "type": "boolean",
                            "description": "Replace every match instead of requiring exactly one.",
                            "default": False,
                        },
                    },
                    "required": ["path", "old_text", "new_text"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "sandbox_shell",
                "description": (
                    "Run a filtered shell command inside ./data/workbench/<repo_name>/ under kernel bwrap isolation "
                    "(network disabled, host dirs read-only with secret overlays, only target workbench writable)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "repo_name": {
                            "type": "string",
                            "description": "Workbench directory name returned by sandbox_setup.",
                        },
                        "command": {
                            "type": "string",
                            "description": "Shell command to execute inside the workbench.",
                        },
                        "timeout": {
                            "type": "integer",
                            "description": "Execution timeout in seconds (clamped 5-90).",
                            "default": 60,
                        },
                    },
                    "required": ["repo_name", "command"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "sandbox_handoff",
                "description": (
                    "Verify the workbench is clean with >= 1 commit ahead of target branch and emit a structured "
                    "Git Handoff Card with programmatically generated merge commands for human review."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "repo_name": {
                            "type": "string",
                            "description": "Workbench directory name.",
                        },
                        "summary": {
                            "type": "string",
                            "description": "Concise summary of the proposed changes.",
                        },
                        "tests_ran": {
                            "type": "boolean",
                            "description": "True only if tests/checks actually ran and passed in the workbench.",
                        },
                        "test_notes": {
                            "type": "string",
                            "description": "Exact test/check commands and observed results.",
                        },
                    },
                    "required": ["repo_name", "summary", "tests_ran", "test_notes"],
                },
            },
        },
    ],
    "workspace_files": [
        {
            "type": "function",
            "function": {
                "name": "workspace_list",
                "description": "List all files currently in the user's shared workspace directory.",
                "parameters": {
                    "type": "object",
                    "properties": {},
                    "required": [],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "workspace_read",
                "description": "Read a text, PDF, DOCX, ODT, or RTF file from the shared workspace directory.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "Relative file path inside workspace (e.g. 'notes.md').",
                        }
                    },
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "workspace_write",
                "description": "Create or overwrite a text file inside the shared workspace directory.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "Relative file path inside workspace (e.g. 'script.py').",
                        },
                        "content": {
                            "type": "string",
                            "description": "Full text content to write to the file.",
                        },
                    },
                    "required": ["path", "content"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "workspace_edit",
                "description": (
                    "Replace part of an existing text file in the shared workspace directory without rewriting the rest. "
                    "Prefer this over workspace_write for changes to a file that already exists."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "Relative file path inside workspace (e.g. 'script.py').",
                        },
                        "old_text": {
                            "type": "string",
                            "description": "Exact text to replace, copied from the file with its indentation. It must match one place only.",
                        },
                        "new_text": {
                            "type": "string",
                            "description": "Text to put in its place. Empty deletes old_text.",
                        },
                        "replace_all": {
                            "type": "boolean",
                            "description": "Replace every match instead of requiring exactly one.",
                            "default": False,
                        },
                    },
                    "required": ["path", "old_text", "new_text"],
                },
            },
        },
    ],
}


WEB_TOOLS = frozenset({"web_search", "fetch_url"})
PRIVATE_TOOLS = frozenset({"workspace_list", "workspace_read", "workspace_edit", "run_python"})


def get_enabled_tool_schemas(enabled_groups: list[str]) -> list[dict[str, Any]]:
    schemas: list[dict[str, Any]] = []
    for group in enabled_groups:
        schemas.extend(_TOOL_SCHEMAS.get(group, []))
    return schemas


def is_enabled(name: str, enabled_groups: list[str]) -> bool:
    return any(schema["function"]["name"] == name for schema in get_enabled_tool_schemas(enabled_groups))


def reads_private_files(name: str) -> bool:
    if name == "run_python":
        return any(WORKSPACE_DIR.iterdir()) if WORKSPACE_DIR.is_dir() else False
    return name in PRIVATE_TOOLS or name.startswith("sandbox_")


def event_read_private_files(event: dict[str, Any]) -> bool:
    name = str(event.get("name") or "")
    return bool(event.get("private", name in PRIVATE_TOOLS or name.startswith("sandbox_")))


def _workspace_root(workspace: Path | None = None) -> Path:
    return (workspace or WORKSPACE_DIR).resolve()


def safe_workspace_path(rel_path: str, workspace: Path | None = None) -> Path:
    base = workspace or WORKSPACE_DIR
    base.mkdir(parents=True, exist_ok=True)
    cleaned = rel_path.strip().lstrip("/")
    if not cleaned:
        raise ValueError("Path cannot be empty.")
    target = (base / cleaned).resolve()
    root = base.resolve()
    if root not in target.parents and target != root:
        raise ValueError("Access denied: path escapes workspace directory.")
    return target


async def _tool_get_datetime() -> str:
    now_utc = datetime.now(timezone.utc)
    now_local = datetime.now().astimezone()
    return json.dumps(
        {
            "utc": now_utc.isoformat(),
            "local": now_local.isoformat(),
            "weekday": now_local.strftime("%A"),
            "readable": now_local.strftime("%Y-%m-%d %H:%M:%S %Z"),
        },
        indent=2,
    )


def _ddgs_sync(query: str, max_results: int) -> list[dict[str, str]]:
    from ddgs import DDGS

    results: list[dict[str, str]] = []
    with DDGS() as ddgs:
        for item in ddgs.text(query, max_results=max_results):
            results.append(
                {
                    "title": item.get("title", ""),
                    "url": item.get("href", item.get("url", "")),
                    "snippet": item.get("body", item.get("snippet", "")),
                }
            )
    return results


async def _ddg_html_fallback(query: str, max_results: int) -> list[dict[str, str]]:
    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
        resp = await client.post(
            "https://html.duckduckgo.com/html/",
            data={"q": query},
            headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"},
        )
        resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    results: list[dict[str, str]] = []
    for res in soup.select(".result")[:max_results]:
        a = res.select_one("a.result__a")
        snip = res.select_one(".result__snippet")
        if not a:
            continue
        results.append(
            {
                "title": a.get_text(" ", strip=True),
                "url": a.get("href", ""),
                "snippet": snip.get_text(" ", strip=True) if snip else "",
            }
        )
    return results


async def _tool_web_search(query: str, max_results: int = 5) -> str:
    max_results = max(1, min(max_results, 8))
    results: list[dict[str, str]] = []
    try:
        results = await asyncio.to_thread(_ddgs_sync, query, max_results)
    except Exception:
        try:
            results = await _ddg_html_fallback(query, max_results)
        except Exception as exc:
            return f"Web search failed: {exc}"

    if not results:
        return "No search results found."
    return json.dumps(results, indent=2, ensure_ascii=False)


MAX_PAGE_BYTES = 10 * 1024 * 1024
MAX_PAGE_CHARS = 12000


def _page_text(name: str, content_type: str, charset: str | None, data: bytes) -> str:
    if "html" in content_type or b"<html" in data[:500].lower():
        soup = BeautifulSoup(data, "html.parser", from_encoding=charset)
        for tag in soup(["script", "style", "noscript", "svg", "nav", "footer"]):
            tag.decompose()
        return re.sub(r"\n{3,}", "\n\n", soup.get_text("\n", strip=True))
    if content_type.startswith("text/") and charset:
        try:
            return data.decode(charset, errors="replace")
        except LookupError:
            pass
    return extract_text_from_bytes(name, data)["content"] if data else ""


async def _tool_fetch_url(url: str) -> str:
    if urlparse(url).scheme not in ("http", "https"):
        return "Error: URL must start with http:// or https://"
    try:
        page = await web_fetch.fetch(url, MAX_PAGE_BYTES)
        if page.cut and page.data.startswith(b"%PDF-"):
            return f"Error: this PDF is larger than {MAX_PAGE_BYTES // 1024**2} MB"
        name = Path(urlparse(page.url).path).name or "page.txt"
        text = await asyncio.to_thread(_page_text, name, page.content_type, page.charset or None, page.data)
    except web_fetch.BlockedAddress as exc:
        return f"Error: {exc}"
    except TimeoutError:
        return f"Failed to fetch URL: it took longer than {web_fetch.TOTAL_SECONDS:.0f} seconds"
    except Exception as exc:
        return f"Failed to fetch URL: {str(exc) or type(exc).__name__}"

    if len(text) > MAX_PAGE_CHARS:
        text = text[:MAX_PAGE_CHARS] + f"\n\n[...truncated to {MAX_PAGE_CHARS:,} characters...]"
    return text or "(Page returned no readable text)"


async def _tool_run_python(code: str, workspace: Path | None = None) -> str:
    out = await sandbox.run_python_sandboxed(code, workspace_dir=workspace or WORKSPACE_DIR, timeout=30)
    return json.dumps(out, indent=2, ensure_ascii=False)


def save_upload(name: str, data: bytes) -> str:
    first = Path(name)
    saved, number = name, 1
    while True:
        try:
            write_bytes(_workspace_root(), safe_workspace_path(saved), data, only_new=True)
            return saved
        except FileExistsError:
            number += 1
            saved = f"{first.stem} ({number}){first.suffix}"


def list_workspace_files(workspace: Path | None = None) -> tuple[list[dict[str, Any]], int]:
    base = workspace or WORKSPACE_DIR
    base.mkdir(parents=True, exist_ok=True)
    root = base.resolve()
    found: list[tuple[float, int, str]] = []
    for folder, _, names in os.walk(root):
        for name in names:
            path = Path(folder) / name
            if name.startswith(OWN_FILE_PREFIX):
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            if S_ISREG(stat.st_mode):
                found.append((stat.st_mtime, stat.st_size, str(path.relative_to(root))))
    newest = sorted(found, reverse=True)[:MAX_LISTED_FILES]
    files = [
        {"path": path, "size": size, "modified": datetime.fromtimestamp(modified, tz=timezone.utc).isoformat()}
        for modified, size, path in sorted(newest, key=lambda item: item[2])
    ]
    return files, len(found)


async def _tool_workspace_list(workspace: Path | None = None) -> str:
    files, total = await asyncio.to_thread(list_workspace_files, workspace)
    if not files:
        return "Workspace is currently empty."
    listed = json.dumps(files, indent=2)
    return listed if total == len(files) else f"{listed}\n\n[The newest {len(files)} of {total:,} files are listed.]"


async def _tool_workspace_read(path: str, workspace: Path | None = None) -> str:
    target = safe_workspace_path(path, workspace)
    if not target.exists() or not target.is_file():
        return f"Error: File '{path}' does not exist in workspace."
    data, size = await asyncio.to_thread(read_bytes, _workspace_root(workspace), target, MAX_UPLOAD_BYTES)
    if target.suffix.lower() in (".pdf", ".docx", ".odt", ".rtf"):
        if size > len(data):
            return f"Error: '{path}' is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB, so its text can't be extracted."
        extracted = await asyncio.to_thread(extract_text_from_bytes, target.name, data, max_chars=32000)
        return extracted["content"]
    text = decode_bytes(data)
    if len(text) > 32000:
        total = f"{len(text):,} characters" if size == len(data) else f"{size:,} bytes"
        text = (
            text[:32000]
            + f"\n\n[...only the first 32,000 of {total} are shown. "
            "The file on disk is complete; use run_python to read the rest...]"
        )
    return text


async def _tool_workspace_write(path: str, content: str, workspace: Path | None = None) -> str:
    target = safe_workspace_path(path, workspace)
    await asyncio.to_thread(write_bytes, _workspace_root(workspace), target, content.encode("utf-8"))
    return f"Saved {len(content)} characters to workspace/{path}"


async def _tool_workspace_edit(
    path: str, old_text: str, new_text: str, replace_all: bool = False, workspace: Path | None = None
) -> str:
    target = safe_workspace_path(path, workspace)
    if not target.is_file():
        return f"Error: File '{path}' does not exist in workspace."
    count = await asyncio.to_thread(replace_in_file, target, old_text, new_text, replace_all, _workspace_root(workspace))
    return f"Replaced {count} {'place' if count == 1 else 'places'} in workspace/{path}"


def _number(value: Any, default: int) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError, OverflowError):
        return default


def _flag(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes")
    return bool(value)


async def _tool_settings(name: str, arguments: dict[str, Any], context: dict[str, Any]) -> str:
    conv_id = context.get("conv_id")
    if name == "get_settings":
        return await harness_settings.describe(conv_id)
    try:
        if name == "save_preset":
            result = await harness_settings.save_preset(conv_id, str(arguments.get("name", "")), source="model")
        else:
            changes = arguments.get("changes")
            if isinstance(changes, str):
                try:
                    changes = json.loads(changes)
                except json.JSONDecodeError:
                    return "Error: changes must be a JSON object of setting name to value"
            if not isinstance(changes, dict) or not changes:
                return "Error: changes must be an object of setting name to value"
            result = await harness_settings.propose(
                conv_id,
                changes,
                source="model",
                reason=str(arguments.get("reason", "")),
                untrusted_input=bool(context.get("untrusted_input")),
            )
    except harness_settings.SettingError as exc:
        return f"Error: {exc}"
    if result.get("change"):
        context.setdefault("events", []).append(("settings_change", harness_settings.card_for_ui(result["change"])))
    return harness_settings.tool_result(result)


async def execute_tool(
    name: str,
    arguments: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> str:
    workspace = (context or {}).get("workspace_dir")
    enabled = (context or {}).get("enabled_tools")
    if enabled is not None and not is_enabled(name, enabled) and is_enabled(name, list(_TOOL_SCHEMAS)):
        return f"Error: the tool {name!r} is turned off in this chat, so nothing was run."
    try:
        if name == "harness_help":
            return harness_help.lookup(str(arguments.get("topic", "")))
        if name == "harness_status":
            return await harness_help.status_text(str(arguments.get("part") or "overview"), context)
        if name in ("get_settings", "change_settings", "save_preset"):
            return await _tool_settings(name, arguments, context or {})
        if name == "get_datetime":
            return await _tool_get_datetime()
        if name == "web_search":
            return await _tool_web_search(
                query=str(arguments.get("query", "")),
                max_results=_number(arguments.get("max_results"), 5),
            )
        if name == "fetch_url":
            return await _tool_fetch_url(str(arguments.get("url", "")))
        if name == "run_python":
            return await _tool_run_python(str(arguments.get("code", "")), workspace)
        if name == "workspace_list":
            return await _tool_workspace_list(workspace)
        if name == "workspace_read":
            return await _tool_workspace_read(str(arguments.get("path", "")), workspace)
        if name == "workspace_write":
            return await _tool_workspace_write(
                path=str(arguments.get("path", "")),
                content=str(arguments.get("content", "")),
                workspace=workspace,
            )
        if name == "workspace_edit":
            return await _tool_workspace_edit(
                path=str(arguments.get("path", "")),
                old_text=str(arguments.get("old_text", "")),
                new_text=str(arguments.get("new_text", "")),
                replace_all=_flag(arguments.get("replace_all")),
                workspace=workspace,
            )
        if name == "sandbox_list_repos":
            res = await asyncio.to_thread(sandbox.list_repos)
            return json.dumps(res, indent=2, ensure_ascii=False)
        if name == "sandbox_setup":
            res = await asyncio.to_thread(
                sandbox.setup_workbench,
                str(arguments.get("repo_path", "")),
                str(arguments.get("task_slug", "")),
            )
            return json.dumps(res, indent=2, ensure_ascii=False)
        if name == "sandbox_list_files":
            res = await asyncio.to_thread(
                sandbox.sandbox_list_files,
                str(arguments.get("path", "")),
                _number(arguments.get("max_depth"), 2),
            )
            return json.dumps(res, indent=2, ensure_ascii=False)
        if name == "sandbox_read_file":
            res = await asyncio.to_thread(
                sandbox.sandbox_read_file,
                str(arguments.get("path", "")),
                _number(arguments.get("start_line"), 1),
                _number(arguments.get("end_line"), 300),
            )
            return json.dumps(res, indent=2, ensure_ascii=False)
        if name == "sandbox_write_file":
            res = await asyncio.to_thread(
                sandbox.sandbox_write_file,
                str(arguments.get("path", "")),
                str(arguments.get("content", "")),
            )
            return json.dumps(res, indent=2, ensure_ascii=False)
        if name == "sandbox_edit_file":
            res = await asyncio.to_thread(
                sandbox.sandbox_edit_file,
                str(arguments.get("path", "")),
                str(arguments.get("old_text", "")),
                str(arguments.get("new_text", "")),
                _flag(arguments.get("replace_all")),
            )
            return json.dumps(res, indent=2, ensure_ascii=False)
        if name == "sandbox_shell":
            res = await sandbox.sandbox_shell(
                repo_name=str(arguments.get("repo_name", "")),
                command=str(arguments.get("command", "")),
                timeout=_number(arguments.get("timeout"), 60),
            )
            return json.dumps(res, indent=2, ensure_ascii=False)
        if name == "sandbox_handoff":
            res = await asyncio.to_thread(
                sandbox.sandbox_handoff,
                str(arguments.get("repo_name", "")),
                str(arguments.get("summary", "")),
                _flag(arguments.get("tests_ran")),
                str(arguments.get("test_notes", "")),
            )
            return json.dumps(res, indent=2, ensure_ascii=False)
        return f"Error: Unknown tool '{name}'"
    except Exception as exc:
        return f"Tool execution error ({name}): {exc}"
