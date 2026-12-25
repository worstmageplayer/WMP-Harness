import asyncio
import json
import logging
import random
import re
import shutil
import tempfile
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, NamedTuple

from . import docker_control as dc
from . import history, model_library, sandbox, system_monitor
from .atomic_files import write_json
from .compare_tasks import GROUPS
from .config import DATA_DIR, PRESETS
from .llm_client import get_llama_status, stream_chat_completion
from .tools import execute_tool, get_enabled_tool_schemas

logger = logging.getLogger(__name__)

RESULTS_FILE = DATA_DIR / "compare.json"
STEP_LIMIT = 8
TASK_SECONDS = 300
LONG_STEP_LIMIT = 24
LONG_TASK_SECONDS = 900
POINTS = 10
LOAD_SECONDS = 900
KEEP_RESULTS = 40
_ENV_KEYS = ("MODEL_REPO", "MODEL_QUANT", "MODEL_ALIAS", "LLAMA_EXTRA_ARGS", "MODEL_FILE", "MMPROJ_FILE")
_FAILED_STATES = {"exited", "restarting", "dead", "not_created", "docker_unavailable"}
_SYSTEM_PROMPT = (
    "You are a software engineering assistant with a Python sandbox and a workspace folder. "
    "Use the tools when they help. Follow the requested answer format exactly."
)

_READING = "Reading prompt"
_RATE_SECONDS = 2.0


class Grade(NamedTuple):
    points: int
    missed: list[str]


Check = Callable[[Path, list[str]], Awaitable[bool | Grade]]


class Task:
    def __init__(self, task_id: str, name: str, files: dict[str, Any], turns: list[str], check: Check, forget: bool = False, points: int = 1, version: int = 1):
        self.id = task_id
        self.name = name
        self.files = files
        self.turns = turns
        self.check = check
        self.forget = forget
        self.points = points
        self.version = version

    @property
    def steps(self) -> int:
        return STEP_LIMIT if self.points == 1 else LONG_STEP_LIMIT

    @property
    def seconds(self) -> float:
        return TASK_SECONDS if self.points == 1 else LONG_TASK_SECONDS


class Live:
    def __init__(self) -> None:
        self.id = uuid.uuid4().hex[:8]
        self.began = time.monotonic()
        self.took: float | None = None
        self.attempt_began: float | None = None
        self.attempt = 0
        self.step = 0
        self.steps = STEP_LIMIT
        self.limit: float = TASK_SECONDS
        self.feed: list[dict[str, str]] = []
        self.set_phase("Loading model")

    def set_phase(self, phase: str) -> None:
        self.phase = phase
        self.since = time.monotonic()
        self.tokens = 0
        self.stamps: deque[float] = deque()
        self.prompt: dict[str, int] | None = None

    def start_attempt(self, task: Task) -> None:
        self.attempt += 1
        self.steps = task.steps
        self.limit = task.seconds
        self.attempt_began = time.monotonic()
        self.step = 0
        self.feed = []
        self.set_phase(_READING)

    def leave_attempt(self, phase: str) -> None:
        self.attempt_began = None
        self.set_phase(phase)

    def finish(self, phase: str) -> None:
        self.took = time.monotonic() - self.began
        self.leave_attempt(phase)

    def start_step(self) -> None:
        self.step += 1
        self.set_phase(_READING)

    def _write(self, phase: str) -> None:
        if self.phase != phase:
            self.set_phase(phase)
        self.tokens += 1
        self.stamps.append(time.monotonic())

    def _add_text(self, kind: str, text: str) -> None:
        if not self.feed or self.feed[-1]["kind"] != kind:
            text = text.lstrip()
            if not text:
                return
            self.feed.append({"kind": kind, "text": ""})
        self.feed[-1]["text"] += text

    def follow(self, event: dict[str, Any]) -> None:
        kind = event["type"]
        if kind == "prompt_progress":
            self.prompt = {"processed": event["processed"], "total": event["total"]}
        elif kind == "thinking_delta":
            self._write("Thinking")
            self._add_text("thinking", event["text"])
        elif kind == "content_delta":
            if event["text"].strip() or self.phase == "Writing":
                self._write("Writing")
            self._add_text("text", event["text"])
        elif kind == "tool_call_delta":
            self._write("Writing code" if event["name"] == "run_python" else "Writing tool call")

    def start_tool(self, name: str, args: Any) -> None:
        self.set_phase("Running code" if name == "run_python" else "Running tool")
        self.feed.append({"kind": "tool", "name": name, "arg": _arg_preview(args), "result": ""})

    def end_tool(self, result: str) -> None:
        self.feed[-1]["result"] = _result_preview(result)

    def view(self) -> dict[str, Any]:
        now = time.monotonic()
        while self.stamps and now - self.stamps[0] > _RATE_SECONDS:
            self.stamps.popleft()
        window = min(_RATE_SECONDS, now - self.since)
        return {
            "phase": self.phase,
            "phase_sec": round(now - self.since, 1),
            "attempt": f"{self.id}-{self.attempt}",
            "attempt_sec": None if self.attempt_began is None else round(now - self.attempt_began, 1),
            "limit_sec": self.limit,
            "took_sec": self.took,
            "step": self.step,
            "steps": self.steps,
            "tokens": self.tokens,
            "tps": round(len(self.stamps) / window, 1) if window >= 0.5 else 0.0,
            "prompt": self.prompt,
            "feed": self.feed,
        }


def _first_line(text: str) -> str:
    return next((line.strip()[:200] for line in text.splitlines() if line.strip()), "")


def _result_preview(result: str) -> str:
    try:
        data = json.loads(result)
    except ValueError:
        return _first_line(result)
    if not isinstance(data, dict) or "exit_code" not in data:
        return ""
    if data.get("stopped"):
        return _first_line(data["stopped"])
    if data["exit_code"] == 0:
        return _first_line(data["stdout"]) or "exit 0"
    return _first_line("\n".join(reversed(data["stderr"].splitlines()))) or f"exit {data['exit_code']}"


def _arg_preview(args: Any) -> str:
    if not isinstance(args, dict):
        return ""
    texts = [args.get("path"), *args.values()]
    return next((_first_line(t) for t in texts if isinstance(t, str) and t.strip()), "")


def last_number(text: str) -> float | None:
    found = re.findall(r"-?\d[\d,]*(?:\.\d+)?", text)
    return float(found[-1].replace(",", "")) if found else None


def _answer_is(value: float) -> Check:
    async def check(_: Path, answers: list[str]) -> bool:
        number = last_number(answers[-1])
        return number is not None and abs(number - value) < 0.005

    return check


def _answer_has(*words: str) -> Check:
    async def check(_: Path, answers: list[str]) -> bool:
        return all(w.lower() in answers[-1].lower() for w in words)

    return check


def _passes(code: str) -> Check:
    async def check(work: Path, _: list[str]) -> bool:
        nonce = uuid.uuid4().hex
        script = f"import sys\nsys.path.insert(0, '.')\n{code}\nprint('{nonce}')\n"
        result = await sandbox.run_python_sandboxed(script, workspace_dir=work, timeout=20)
        return result["exit_code"] == 0 and nonce in result["stdout"]

    return check


def _strip_fence(text: str) -> str:
    match = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    return (match.group(1) if match else text).strip()


def _answer_json(expected: Any) -> Check:
    async def check(_: Path, answers: list[str]) -> bool:
        try:
            return json.loads(_strip_fence(answers[-1])) == expected
        except ValueError:
            return False

    return check


_GRADER = """import json, os, signal, sys
sys.path.insert(0, '.')
SCRIPT = os.path.basename(sys.argv[0])
ANSWERS, GROUPS, NONCE = json.loads(DATA)


def passes(code):
    pid = os.fork()
    if pid == 0:
        try:
            signal.alarm(5)
            quiet = os.open(os.devnull, os.O_WRONLY)
            os.dup2(quiet, 1)
            os.dup2(quiet, 2)
            exec(code, {'ANSWERS': ANSWERS, 'SCRIPT': SCRIPT, '__name__': 'check'})
        except BaseException:
            os._exit(1)
        os._exit(0)
    return os.waitpid(pid, 0)[1] == 0


print(NONCE, json.dumps([[passes(code) for code in group] for group in GROUPS]))
"""


def _graded(spec: dict[str, Any]) -> Check:
    must, setup, checks = spec.get("must", {}), spec["setup"], spec["checks"]

    async def check(work: Path, answers: list[str]) -> Grade:
        nonce = uuid.uuid4().hex
        data = json.dumps([answers, [list(must.values()), [setup], [f"{setup}\n{c}" for c in checks.values()]], nonce])
        result = await sandbox.run_python_sandboxed(f"DATA = {data!r}\n{_GRADER}", workspace_dir=work, timeout=90)
        if result.get("stopped"):
            return Grade(0, ["The checks took too long"])
        found = re.search(rf"{nonce} (.*)", result["stdout"])
        if not found:
            return Grade(0, ["The checks couldn't run"])
        kept, ready, passed = json.loads(found.group(1))
        broken = [label for label, ok in zip(must, kept) if not ok]
        if broken:
            return Grade(0, broken)
        if not ready[0] and "broken" in spec:
            return Grade(0, [spec["broken"]])
        worth = spec.get("points", {})
        points = sum(worth.get(label, 1) for label, ok in zip(checks, passed) if ok)
        return Grade(points, [label for label, ok in zip(checks, passed) if not ok])

    return check


def _long_task(spec: dict[str, Any]) -> Task:
    return Task(spec["id"], spec["name"], spec["files"], spec["turns"], _graded(spec), points=POINTS, version=spec.get("version", 1))


def _build_tasks() -> list[Task]:
    rng = random.Random(7)

    services = ("auth", "payments", "search", "mailer")
    levels = ("INFO", "INFO", "INFO", "WARN", "ERROR")
    log_lines, errors = [], 0
    for i in range(600):
        service, level = rng.choice(services), rng.choice(levels)
        errors += service == "payments" and level == "ERROR"
        log_lines.append(f"2026-03-{i // 60 + 1:02d}T{i % 24:02d}:{i % 60:02d}:00 {level} {service} request {rng.randint(1000, 9999)}")

    regions = ("north", "south", "east", "west")
    totals = dict.fromkeys(regions, 0)
    rows = ["order_id,region,units,unit_price"]
    for i in range(300):
        region, units, price = rng.choice(regions), rng.randint(1, 9), rng.randint(5, 80)
        totals[region] += units * price
        rows.append(f"{i + 1},{region},{units},{price}")
    best = max(totals, key=lambda r: totals[r])

    nouns = ("shelf", "cart", "valve", "ladder", "crate", "pallet", "scanner", "forklift")
    colours = ("green", "blue", "grey", "yellow", "white")
    notes = [
        f"Note {i + 1}: the {rng.choice(colours)} {rng.choice(nouns)} in bay {rng.randint(1, 90)} was checked and needs no work."
        for i in range(450)
    ]
    notes[171] = "Note 172: the spare key for the archive room is kept in locker 5831."
    notes[388] = "Note 389: the archive room alarm code was changed to 2046."

    return [
        Task(
            "fix_bug",
            "Fix a bug",
            {
                "stats.py": (
                    "def median(values):\n"
                    "    values.sort()\n"
                    "    middle = len(values) // 2\n"
                    "    return values[middle]\n\n\n"
                    "def spread(values):\n"
                    "    return max(values) - min(values)\n"
                )
            },
            [
                "median() in stats.py is wrong for lists with an even length, and it changes the caller's list. "
                "Fix both problems in the file and leave spread() as it is."
            ],
            _passes(
                "from stats import median, spread\n"
                "data = [9, 1, 4, 2]\n"
                "assert median(data) == 3\n"
                "assert data == [9, 1, 4, 2]\n"
                "assert median([5, 1, 3]) == 3\n"
                "assert spread([5, 1, 3]) == 4"
            ),
        ),
        Task(
            "write_function",
            "Write a module",
            {},
            [
                "Create ranges.py with a function merge_ranges(ranges). It takes a list of (start, end) integer tuples in any "
                "order and returns a sorted list of tuples with overlapping or touching ranges merged. "
                "(1, 3) and (3, 5) touch; (1, 3) and (4, 5) don't. An empty list returns an empty list."
            ],
            _passes(
                "from ranges import merge_ranges\n"
                "def run(r):\n"
                "    return [tuple(x) for x in merge_ranges(r)]\n"
                "assert run([]) == []\n"
                "assert run([(4, 5), (1, 3)]) == [(1, 3), (4, 5)]\n"
                "assert run([(3, 5), (1, 3)]) == [(1, 5)]\n"
                "assert run([(1, 10), (2, 3), (9, 12), (20, 21)]) == [(1, 12), (20, 21)]"
            ),
        ),
        Task(
            "rename",
            "Rename across files",
            {
                "pricing.py": "def calc_total(items):\n    return sum(price * count for price, count in items)\n",
                "invoice.py": (
                    "from pricing import calc_total\n\n\n"
                    "def invoice_line(items):\n    return f\"Total: {calc_total(items)}\"\n"
                ),
                "report.py": (
                    "import pricing\n\n\n"
                    "def report(orders):\n    return [pricing.calc_total(order) for order in orders]\n"
                ),
            },
            ["Rename the function calc_total to order_total in every Python file in the workspace. Change nothing else."],
            _passes(
                "import pathlib\n"
                "import pricing, invoice, report\n"
                "text = ''.join(pathlib.Path(n).read_text() for n in ('pricing.py', 'invoice.py', 'report.py'))\n"
                "assert 'calc_total' not in text\n"
                "assert pricing.order_total([(2, 3)]) == 6\n"
                "assert invoice.invoice_line([(2, 3)]) == 'Total: 6'\n"
                "assert report.report([[(2, 3)], [(1, 4)]]) == [6, 4]"
            ),
        ),
        Task(
            "search_log",
            "Search a log",
            {"server.log": "\n".join(log_lines) + "\n"},
            ["How many ERROR lines from the payments service are in server.log? Answer with only the number."],
            _answer_is(errors),
        ),
        Task(
            "summarise_csv",
            "Summarise a CSV",
            {"orders.csv": "\n".join(rows) + "\n"},
            [
                "Work out the revenue (units times unit_price) per region in orders.csv. Write result.json with exactly two "
                "keys: best_region, the region with the highest revenue, and revenue, that region's revenue as a number."
            ],
            _passes(
                "import json\n"
                f"assert json.load(open('result.json')) == {{'best_region': {best!r}, 'revenue': {totals[best]}}}"
            ),
        ),
        Task(
            "calculate",
            "Calculate",
            {},
            ["What is the sum of all prime numbers below 100,000? Answer with only the number."],
            _answer_is(454396537),
        ),
        Task(
            "logic",
            "Solve a puzzle",
            {},
            [
                "Ana, Ben, Cleo, Dev and Eli ran a race with no ties. Eli finished directly before Ben. Ben finished directly "
                "before Dev. Ana finished after Dev. Cleo was neither first nor last. "
                "Answer with only a JSON list of the five names from first to last."
            ],
            _answer_json(["Eli", "Ben", "Dev", "Cleo", "Ana"]),
        ),
        Task(
            "exact_format",
            "Exact JSON",
            {},
            [
                "Turn this into JSON: \"Order 7714 for Mira Holt: two lamps at 34.50 each and one rug at 120. Gift wrap: no.\" "
                "Use the keys order_id (number), customer (string), items (list of objects with name, quantity and unit_price, "
                "names in singular lower case) and gift_wrap (boolean). Answer with only the JSON."
            ],
            _answer_json(
                {
                    "order_id": 7714,
                    "customer": "Mira Holt",
                    "items": [
                        {"name": "lamp", "quantity": 2, "unit_price": 34.5},
                        {"name": "rug", "quantity": 1, "unit_price": 120},
                    ],
                    "gift_wrap": False,
                }
            ),
        ),
        Task(
            "remember",
            "Remember a file",
            {"service.ini": "[server]\nport = 8471\ntimeout = 95\nregion = eu-north\nworkers = 6\n"},
            [
                "Read service.ini and tell me the port.",
                "The file is gone now. From what you read before, what were the timeout and the region?",
            ],
            _answer_has("95", "eu-north"),
            forget=True,
        ),
        Task(
            "long_text",
            "Find in long text",
            {},
            [
                "\n".join(notes)
                + "\n\nFrom the notes above: which locker holds the spare key for the archive room, and what is the alarm code? "
                "Answer with only the two numbers."
            ],
            _answer_has("5831", "2046"),
        ),
    ]


TASKS = {"easy": _build_tasks(), **{group: [_long_task(spec) for spec in specs] for group, specs in GROUPS.items()}}
ALL_TASKS = [task for tasks in TASKS.values() for task in tasks]

_task: asyncio.Task[None] | None = None
_restart_after = True
_progress: dict[str, Any] = {}
_live: Live | None = None


def _load() -> dict[str, Any]:
    try:
        data = json.loads(RESULTS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {"results": data.get("results") or [], "restore": data.get("restore")} if isinstance(data, dict) else {"results": [], "restore": None}


def _save(data: dict[str, Any]) -> None:
    write_json(RESULTS_FILE, data)


def _store_result(result: dict[str, Any]) -> None:
    data = _load()
    others = [r for r in data["results"] if r["id"] != result["id"]]
    data["results"] = [*others, result][-KEEP_RESULTS:]
    _save(data)


def _set_restore(restore: dict[str, Any] | None) -> None:
    _save({**_load(), "restore": restore})


def is_running() -> bool:
    return _task is not None and not _task.done()


def snapshot() -> dict[str, Any]:
    return {
        "running": is_running(),
        "progress": dict(_progress) if is_running() else None,
        "live": _live.view() if _live else None,
        "groups": [
            {"id": group, "points": tasks[0].points, "tasks": [{"id": t.id, "name": t.name, "version": t.version} for t in tasks]} for group, tasks in TASKS.items()
        ],
        "results": _load()["results"],
        "keep_results": KEEP_RESULTS,
    }


def delete_result(result_id: str) -> bool:
    data = _load()
    kept = [r for r in data["results"] if r["id"] != result_id]
    if len(kept) == len(data["results"]):
        return False
    _save({**data, "results": kept})
    return True


COMPARE_TOOLS = ["run_python", "workspace_files"]


async def run_turns(task: Task, work: Path, stats: dict[str, float], n_ctx: int, live: Live, answers: list[str]) -> None:
    preset = PRESETS["coding"]
    gen = {k: preset[k] for k in ("temperature", "top_p", "top_k", "min_p", "presence_penalty", "enable_thinking")}
    schemas = get_enabled_tool_schemas(COMPARE_TOOLS)
    messages: list[dict[str, Any]] = [{"role": "system", "content": _SYSTEM_PROMPT}]
    trimmed: set[str] = set()
    for number, turn in enumerate(task.turns):
        if number and task.forget:
            for name in task.files:
                (work / name).unlink(missing_ok=True)
        messages.append({"role": "user", "content": turn})
        answer = ""
        for _ in range(task.steps):
            live.start_step()
            end: dict[str, Any] = {}
            request = await history.fit_to_context(messages, schemas, n_ctx, trimmed)
            async for event in stream_chat_completion(request, tools=schemas, **gen):
                if event["type"] == "completion_end":
                    end = event
                else:
                    live.follow(event)
            metrics = end["metrics"]
            for tokens, rate, name in (("completion_tokens", "gen_tps", "gen"), ("prompt_tokens", "prompt_tps", "prompt")):
                if metrics[rate] > 0:
                    stats[f"{name}_tokens"] += metrics[tokens]
                    stats[f"{name}_sec"] += metrics[tokens] / metrics[rate]
            reply: dict[str, Any] = {"role": "assistant", "content": end["content"]}
            if end["thinking"]:
                reply["reasoning_content"] = end["thinking"]
            calls = end["tool_calls"] if end["finish_reason"] != "length" else []
            parsed = []
            for call in calls:
                try:
                    args = json.loads(call["function"]["arguments"] or "{}")
                except ValueError:
                    args = None
                    call["function"]["arguments"] = "{}"
                parsed.append((call, args))
            if calls:
                reply["tool_calls"] = calls
            messages.append(reply)
            answer = end["content"]
            if not calls:
                break
            for call, args in parsed:
                live.start_tool(call["function"]["name"], args)
                if isinstance(args, dict):
                    result = await execute_tool(call["function"]["name"], args, {"workspace_dir": work, "enabled_tools": COMPARE_TOOLS})
                else:
                    result = "Error: the arguments were not a valid JSON object."
                live.end_tool(result)
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
        answers.append(answer)


async def run_task(task: Task, stats: dict[str, float], n_ctx: int, live: Live) -> tuple[str, Grade]:
    root = DATA_DIR / "compare-work"
    root.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(dir=root))
    try:
        for name, content in task.files.items():
            path = work / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content if isinstance(content, bytes) else content.encode())
        live.start_attempt(task)
        answers: list[str] = []
        cut = ""
        try:
            async with asyncio.timeout(task.seconds):
                await run_turns(task, work, stats, n_ctx, live, answers)
        except TimeoutError:
            cut = "slow"
        except RuntimeError as exc:
            if "exceed_context_size" not in str(exc):
                raise
            cut = "wrong"
        if cut and task.points == 1:
            return cut, Grade(0, [])
        live.set_phase("Checking")
        checked = await task.check(work, answers)
        grade = checked if isinstance(checked, Grade) else Grade(int(checked), [])
        return cut or ("passed" if grade.points == task.points else "wrong"), grade
    finally:
        shutil.rmtree(work, ignore_errors=True)


async def _to_the_end(work: Awaitable[Any]) -> Any:
    inner = asyncio.ensure_future(work)
    try:
        return await asyncio.shield(inner)
    except asyncio.CancelledError:
        await asyncio.wait({inner})
        raise


async def _wait_ready() -> int:
    deadline = time.monotonic() + LOAD_SECONDS
    while time.monotonic() < deadline:
        status = await get_llama_status()
        if status["state"] == "ready":
            return int(status.get("n_ctx") or 0)
        if dc.image_download()["active"]:
            deadline = time.monotonic() + LOAD_SECONDS
            await asyncio.sleep(1)
            continue
        state = (await dc.get_container_status())["state"]
        if state in _FAILED_STATES:
            raise RuntimeError(await dc.last_start_error() or "llama-server didn't start")
        await asyncio.sleep(1)
    raise RuntimeError("The model took too long to load")


async def _run_entry(entry: dict[str, Any], repeats: int, live: Live) -> None:
    result: dict[str, Any] = {
        "id": uuid.uuid4().hex[:12],
        "created_at": datetime.now(timezone.utc).isoformat(),
        "state": "running",
        "error": "",
        "repeats": repeats,
        **{k: entry[k] for k in ("repo", "alias", "quant", "extra_args")},
        "load_sec": None,
        "gen_tps": None,
        "prompt_tps": None,
        "vram_mib": None,
        "ram_gb": None,
        "tasks": {},
    }
    stats = dict.fromkeys(("gen_tokens", "gen_sec", "prompt_tokens", "prompt_sec"), 0.0)
    try:
        _progress.update(phase="loading", task="", task_index=0, run=0)
        live.leave_attempt("Loading model")
        live.feed = []
        _store_result(result)
        started = time.monotonic()
        switched = await _to_the_end(
            dc.switch_model(
                quant=entry["quant"],
                model_repo=entry["repo"],
                model_alias=entry["alias"],
                extra_args=entry["extra_args"],
                model_file=entry["model_file"],
            )
        )
        if not switched["ok"]:
            raise RuntimeError((switched["restart"].get("stderr") or "llama-server didn't start")[-300:])
        n_ctx = await _wait_ready()
        result["load_sec"] = round(time.monotonic() - started, 1)
        for index, task in enumerate(ALL_TASKS, 1):
            _progress.update(phase="testing", task=task.name, task_index=index, task_id=task.id)
            score = result["tasks"][task.id] = {"passed": 0, "runs": 0, "sec": 0.0, "outcomes": [], "points": [], "missed": [], "version": task.version}
            for number in range(repeats):
                _progress["run"] = number + 1
                began = time.monotonic()
                outcome, grade = await run_task(task, stats, n_ctx, live)
                score["runs"] += 1
                score["passed"] += outcome == "passed"
                score["outcomes"].append(outcome)
                score["points"].append(grade.points)
                score["missed"].append(grade.missed)
                score["sec"] = round(score["sec"] + time.monotonic() - began, 1)
                for kind in ("gen", "prompt"):
                    if stats[f"{kind}_sec"]:
                        result[f"{kind}_tps"] = round(stats[f"{kind}_tokens"] / stats[f"{kind}_sec"], 1)
                _store_result(result)
        gpu = (await system_monitor.get_telemetry())["gpu"]
        if gpu.get("available"):
            result["vram_mib"] = gpu["model_vram_mib"]
        result["ram_gb"] = await asyncio.to_thread(system_monitor.get_model_ram_gb)
        result["state"] = "done"
    except asyncio.CancelledError:
        result["state"] = "stopped"
        raise
    except Exception as exc:
        logger.exception("Compare stopped on %s", result.get("quant"))
        result["state"] = "error"
        result["error"] = str(exc)[:300] or type(exc).__name__
    finally:
        _store_result(result)


def _env_to_restore(restore: dict[str, Any]) -> dict[str, str]:
    env = dict(restore["env"])
    before = restore.get("choices")
    if before:
        now = model_library.server_choices(env["MODEL_REPO"])
        env.update({key: now[key] for key in now if now[key] != before.get(key)})
    return env


async def _restore(restore: dict[str, Any], restart: bool) -> None:
    dc.write_env_settings(_env_to_restore(restore))
    if restart:
        await (dc.restart_llama() if restore["running"] else dc.stop_llama())
    _set_restore(None)


async def _run(entries: list[dict[str, Any]], repeats: int, restore: dict[str, Any], live: Live) -> None:
    word = "Finished"
    try:
        for number, entry in enumerate(entries):
            _progress.update(entry=number + 1, model=f"{entry['alias']} {entry['quant']}")
            await _run_entry(entry, repeats, live)
    except asyncio.CancelledError:
        word = "Stopped"
    finally:
        _progress.update(phase="restoring", task="")
        live.leave_attempt("Loading your model")
        try:
            await _restore(restore, _restart_after)
        finally:
            live.finish(word)


async def start(entries: list[dict[str, Any]], repeats: int) -> None:
    global _task, _restart_after, _live
    if is_running():
        raise ValueError("Compare is already running")
    if not sandbox.detect_bwrap().get("available"):
        raise ValueError("Compare needs bubblewrap (bwrap) to run the tasks safely")
    container = await dc.get_container_status()
    if not container["available"]:
        raise ValueError("Docker isn't available")
    prepared = []
    for entry in entries:
        repo = dc.validate_repo_name(entry["repo"])
        quant = dc.validate_quant_name(entry["quant"])
        model_file = await asyncio.to_thread(model_library.model_file_for, repo, quant)
        if not model_file or model_library.is_pending(repo, quant):
            raise ValueError(f"{quant} isn't downloaded")
        prepared.append(
            {
                "repo": repo,
                "alias": model_library.get_profile(repo)["alias"],
                "quant": quant,
                "extra_args": dc.validate_extra_args(entry["extra_args"].strip()),
                "model_file": model_file,
            }
        )
    env = dc.read_env_settings()
    restore = {
        "env": {k: env[k] for k in _ENV_KEYS},
        "choices": await asyncio.to_thread(model_library.server_choices, env["MODEL_REPO"]),
        "running": container["running"],
    }
    if is_running():
        raise ValueError("Compare is already running")
    _set_restore(restore)
    _restart_after = True
    _progress.clear()
    _progress.update(
        phase="loading",
        entry=1,
        entries=len(prepared),
        model=f"{prepared[0]['alias']} {prepared[0]['quant']}",
        task="",
        task_index=0,
        tasks=len(ALL_TASKS),
        run=0,
        repeats=repeats,
    )
    _live = Live()
    _task = asyncio.create_task(_run(prepared, repeats, restore, _live))


def request_stop(restart: bool = True) -> None:
    global _restart_after
    if is_running() and _progress.get("phase") not in ("stopping", "restoring"):
        _restart_after = restart
        _progress["phase"] = "stopping"
        _live.leave_attempt("Stopping")
        _task.cancel()


async def stop(restart: bool = True) -> None:
    if is_running():
        request_stop(restart)
        await asyncio.wait({_task})


async def _finish_recovery() -> None:
    if (await dc.get_container_status())["running"]:
        await dc.restart_llama()
    _set_restore(None)


def recover() -> None:
    global _task
    data = _load()
    stale = [r for r in data["results"] if r.get("state") == "running"]
    for result in stale:
        result["state"] = "stopped"
    if stale:
        _save(data)
    if data["restore"]:
        env = _env_to_restore(data["restore"])
        dc.write_env_settings(env)
        _progress.clear()
        _progress.update(
            phase="restoring",
            entry=1,
            entries=1,
            model=f"{env['MODEL_ALIAS']} {env['MODEL_QUANT']}",
            task="",
            task_index=0,
            tasks=len(ALL_TASKS),
            run=0,
            repeats=1,
        )
        _task = asyncio.create_task(_finish_recovery())
