import os
import re
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = PROJECT_ROOT / ".env"
ENV_EXAMPLE_FILE = PROJECT_ROOT / ".env.example"
PID_FILE = PROJECT_ROOT / ".harness.pid"


_QUOTED_VALUE_RE = re.compile(r"""'([^']*)'|"((?:\\.|[^"\\])*)\"""")


def _env_value(raw: str) -> str:
    value = raw.strip()
    quoted = _QUOTED_VALUE_RE.match(value)
    if quoted:
        single, double = quoted.groups()
        return single if single is not None else re.sub(r'\\(["\\$])', r"\1", double)
    return re.split(r"(?:^|\s)#", value, maxsplit=1)[0].rstrip()


def parse_env_file(path: Path) -> dict[str, str]:
    """Safely parse KEY=VALUE pairs from a dotenv file without external deps."""
    parsed: dict[str, str] = {}
    if not path.is_file():
        return parsed
    try:
        raw_text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return parsed

    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not key or not key.replace("_", "").isalnum():
            continue
        parsed[key] = _env_value(value)
    return parsed


def load_env_values() -> dict[str, str]:
    """Load values from .env (falling back to .env.example if .env is absent)."""
    if ENV_FILE.is_file():
        return parse_env_file(ENV_FILE)
    return parse_env_file(ENV_EXAMPLE_FILE)


def get_env(key: str, default: str = "") -> str:
    """Resolve config value with explicit OS environment taking precedence over .env."""
    if key in os.environ and os.environ[key] != "":
        return os.environ[key]
    env_vals = load_env_values()
    if key in env_vals and env_vals[key] != "":
        return env_vals[key]
    return default


def get_env_preserve_empty(key: str, default: str = "") -> str:
    """Resolve config value preserving explicit empty string in OS env or .env."""
    if key in os.environ:
        return os.environ[key]
    env_vals = load_env_values()
    if key in env_vals:
        return env_vals[key]
    return default


def _safe_int(value: str, default: int) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


DEFAULTS: dict[str, str] = {
    "MODEL_REPO": "unsloth/Qwen4-35B-A3B-GGUF",
    "MODEL_QUANT": "UD-Q3_K_XL",
    "MODEL_ALIAS": "Qwen4-35B-A3B",
    "CTX_SIZE": "32768",
    "VRAM_FIT_TARGET_MIB": "1024",
    "CPU_THREADS": "12",
    "IDLE_STOP_MINUTES": "0",
    "LLAMA_EXTRA_ARGS": "",
    "MODEL_FILE": "",
    "MMPROJ_FILE": "",
}


def _env_int(key: str) -> int:
    return _safe_int(get_env(key, DEFAULTS[key]), int(DEFAULTS[key]))


def get_runtime_config() -> dict[str, Any]:
    llama_port = _safe_int(get_env("LLAMA_PORT", "8080"), 8080)
    web_port = _safe_int(get_env("WEB_PORT", "3000"), 3000)
    llama_base_url = get_env("LLAMA_BASE_URL", f"http://127.0.0.1:{llama_port}").rstrip("/")
    return {
        "model_repo": get_env("MODEL_REPO", DEFAULTS["MODEL_REPO"]),
        "model_quant": get_env("MODEL_QUANT", DEFAULTS["MODEL_QUANT"]),
        "model_alias": get_env("MODEL_ALIAS", DEFAULTS["MODEL_ALIAS"]),
        "ctx_size": _env_int("CTX_SIZE"),
        "vram_fit_target_mib": _env_int("VRAM_FIT_TARGET_MIB"),
        "cpu_threads": _env_int("CPU_THREADS"),
        "idle_stop_minutes": max(0, _env_int("IDLE_STOP_MINUTES")),
        "llama_extra_args": get_env_preserve_empty("LLAMA_EXTRA_ARGS", DEFAULTS["LLAMA_EXTRA_ARGS"]),
        "llama_port": llama_port,
        "web_port": web_port,
        "llama_base_url": llama_base_url,
        "llama_api_key": get_env("LLAMA_API_KEY"),
    }


_INITIAL = get_runtime_config()

LLAMA_PORT: int = _INITIAL["llama_port"]
WEB_PORT: int = _INITIAL["web_port"]
LLAMA_BASE_URL: str = _INITIAL["llama_base_url"]
MODEL_ALIAS: str = _INITIAL["model_alias"]
MODEL_REPO: str = _INITIAL["model_repo"]
MODEL_QUANT: str = _INITIAL["model_quant"]
CTX_SIZE: int = _INITIAL["ctx_size"]
VRAM_FIT_TARGET_MIB: int = _INITIAL["vram_fit_target_mib"]
CPU_THREADS: int = _INITIAL["cpu_threads"]
IDLE_STOP_MINUTES: int = _INITIAL["idle_stop_minutes"]

DATA_DIR = Path(get_env("DATA_DIR", str(PROJECT_ROOT / "data")))
WORKSPACE_DIR = Path(get_env("WORKSPACE_DIR", str(DATA_DIR / "workspace")))
WORKBENCH_DIR = Path(get_env("WORKBENCH_DIR", str(DATA_DIR / "workbench")))
SANDBOX_POLICY_PATH = Path(get_env("SANDBOX_POLICY_PATH", str(DATA_DIR / "sandbox_policy.json")))
DB_PATH = DATA_DIR / "harness.db"
OWN_FILE_PREFIX = ".wmp-tmp-"

THINKING_LEVELS = ("minimal", "low", "medium", "high", "xhigh")

MAX_TOOL_STEPS = _safe_int(get_env("MAX_TOOL_STEPS", "16"), 16)

TOOL_GROUPS: list[dict[str, str]] = [
    {
        "id": "web_search",
        "name": "Web search",
        "description": "Search the live web via DuckDuckGo (no API key required).",
    },
    {
        "id": "fetch_url",
        "name": "Fetch webpage",
        "description": "Download and read text from a specific URL.",
    },
    {
        "id": "run_python",
        "name": "Python sandbox",
        "description": "Run Python scripts inside ./data/workspace in a network-isolated bwrap sandbox (30s timeout).",
    },
    {
        "id": "workspace_files",
        "name": "Workspace files",
        "description": "List, read, write, and edit files inside ./data/workspace.",
    },
    {
        "id": "repo_sandbox",
        "name": "Repo sandbox",
        "description": "Read whitelisted git repos and propose, edit, test, and hand off changes in an isolated NVMe workbench.",
    },
    {
        "id": "get_datetime",
        "name": "Date and time",
        "description": "Let the model check the current local/UTC date and time.",
    },
    {
        "id": "harness_help",
        "name": "Harness help",
        "description": "Let the model read the WMP Harness guide and its live settings to answer questions about the harness.",
    },
    {
        "id": "harness_settings",
        "name": "Change settings",
        "description": "Let the model change this chat's settings when you ask. Harness-wide changes wait for you to press Apply.",
    },
]

_HELP_HINT = "For questions about WMP Harness or its current settings/status, call harness_help or harness_status."

PRESETS: dict[str, dict[str, Any]] = {
    "thinking": {
        "id": "thinking",
        "name": "General",
        "description": "Best for complex questions, logic, research, and multi-step problems.",
        "temperature": 1.0,
        "top_p": 0.95,
        "top_k": 20,
        "min_p": 0.01,
        "presence_penalty": 0.0,
        "max_tokens": 0,
        "enable_thinking": True,
        "reasoning_effort": "high",
        "max_tool_steps": MAX_TOOL_STEPS,
        "default_tools": ["get_datetime", "web_search", "fetch_url", "run_python", "workspace_files", "harness_help", "harness_settings"],
        "system_prompt": (
            "You are a helpful AI assistant running locally inside WMP Harness. "
            "Be clear, accurate, and practical. When tools are enabled and genuinely helpful "
            "(such as verifying current facts, running calculations/Python, or reading/writing workspace files), "
            "use them cleanly and summarize the results. "
            + _HELP_HINT
        ),
    },
    "fast": {
        "id": "fast",
        "name": "Fast",
        "description": "Snappy, direct answers with minimal reasoning overhead.",
        "temperature": 0.7,
        "top_p": 0.80,
        "top_k": 20,
        "min_p": 0.01,
        "presence_penalty": 1.2,
        "max_tokens": 0,
        "enable_thinking": False,
        "reasoning_effort": "high",
        "max_tool_steps": MAX_TOOL_STEPS,
        "default_tools": ["get_datetime", "harness_help", "harness_settings"],
        "system_prompt": (
            "You are a concise, helpful local AI assistant. "
            "Give direct, well-structured answers without unnecessary filler. "
            + _HELP_HINT
        ),
    },
    "coding": {
        "id": "coding",
        "name": "Coding",
        "description": "Tuned for programming, debugging, running Python, and managing workspace files.",
        "temperature": 0.6,
        "top_p": 0.95,
        "top_k": 20,
        "min_p": 0.01,
        "presence_penalty": 0.0,
        "max_tokens": 0,
        "enable_thinking": True,
        "reasoning_effort": "high",
        "max_tool_steps": MAX_TOOL_STEPS,
        "default_tools": ["run_python", "workspace_files", "web_search", "fetch_url", "get_datetime", "harness_help", "harness_settings"],
        "system_prompt": (
            "You are an expert software engineering assistant running locally with access to a Python "
            "execution sandbox and a persistent workspace directory (./data/workspace). "
            "Write clean, production-quality code. When helpful, test your code with run_python "
            "or save scripts/files into the workspace so the user can inspect and download them. "
            "Change existing files with workspace_edit instead of rewriting them. "
            + _HELP_HINT
        ),
    },
    "sandbox": {
        "id": "sandbox",
        "name": "Repo",
        "description": "Kernel-isolated Proposal Sandbox for editing whitelisted git repos and preparing human-reviewed merge handoffs.",
        "temperature": 0.4,
        "top_p": 0.95,
        "top_k": 20,
        "min_p": 0.01,
        "presence_penalty": 0.0,
        "max_tokens": 0,
        "enable_thinking": True,
        "reasoning_effort": "high",
        "max_tool_steps": 25,
        "default_tools": ["repo_sandbox", "run_python", "get_datetime", "harness_help", "harness_settings"],
        "system_prompt": (
            "You are an AI coding assistant operating in the kernel-isolated Proposal Sandbox.\n\n"
            "Security & Isolation Model:\n"
            "- Host repositories inside whitelisted directories are strictly READ-ONLY at the kernel (bwrap) level, and secret files (.env, keys, certs, tokens) are masked.\n"
            "- All edits, builds, tests, and git commits happen ONLY inside isolated NVMe workbench clones (./data/workbench/<repo>/).\n"
            "- You NEVER merge into or push to the user's host repository. Only the human reviews and merges the proposed branch.\n\n"
            "Required Workflow:\n"
            "1. Discover repos: Call sandbox_list_repos first. Never guess paths. If no directories are whitelisted, tell the user to add one in the Sandbox tab.\n"
            "2. Setup workbench: Call sandbox_setup(repo_path, task_slug) with a concise kebab-case task_slug to create/update branch wmp/<slug>.\n"
            "   - If sandbox_setup returns status 'dirty_workbench', STOP and ask the user before discarding or modifying uncommitted workbench changes.\n"
            "   - If sandbox_setup reports detached HEAD or no commits, stop and explain clearly.\n"
            "   - If a workbench clone is missing or was pruned after a restart, report that honestly and offer to re-run sandbox_setup.\n"
            "3. Inspect & Edit: Use sandbox_list_files and sandbox_read_file to inspect code. Change existing files with sandbox_edit_file and create new ones with sandbox_write_file. Edits and sandbox_shell work ONLY inside the target workbench.\n"
            "4. Test Before Commit: Always run relevant tests/linters/checks inside sandbox_shell BEFORE committing. Only report tests as passing if you ran them and saw them pass.\n"
            "5. Git Discipline:\n"
            "   - Stay on branch wmp/<slug> and make clean Conventional Commits (feat:, fix:, refactor:, test:, docs:).\n"
            "   - NEVER rebase or rewrite history (never git rebase, git filter-branch, git filter-repo, or git push). Use 'git merge --no-edit' only.\n"
            "   - If merge conflicts occur (during stale-clone sync or after a human merge abort), resolve conflicts inside the workbench, re-run tests, and commit the merge resolution.\n"
            "6. Multi-Repo Sessions: Each repository has its own independent workbench folder; always pass explicit repo_name and generate separate handoffs per repo.\n"
            "7. Handoff: Verify the workbench working tree is clean with at least 1 commit ahead of the target branch, then call sandbox_handoff(repo_name, summary, tests_ran, test_notes).\n\n"
            + _HELP_HINT
        ),
    },
}
