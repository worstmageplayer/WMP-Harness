import asyncio
import json
import time
from typing import Any, AsyncGenerator, NamedTuple

from . import activity, harness_settings, history, runs
from . import database as db
from .config import get_runtime_config
from .llm_client import stream_chat_completion
from .tools import WEB_TOOLS, event_read_private_files, execute_tool, is_enabled, reads_private_files

CHECKPOINT_SECONDS = 5.0
ASK_SECONDS = 15 * 60.0

TOOL_CALL_CUT_OFF = (
    "Error: this tool call was cut off before its arguments were complete, because the reply ran out of room "
    "(the context window filled up, or the Max output limit was reached). Nothing was run and nothing was written. "
    "Split the work into smaller calls, for example several smaller files."
)
TOOL_CALL_STOPPED = "Error: the reply was stopped before this tool finished, so its result is unknown."
TOOL_ARGS_INVALID = "Error: the arguments for this call were not valid JSON, so nothing was run."

WEB_REFUSED = (
    "Error: this chat has read private files, and the user didn't allow this web request. Nothing was sent. "
    "Go on without the web, and don't try again unless the user asks for it."
)

THOUGHT_BREAK = "\n\n---\n\n"

Events = AsyncGenerator[runs.Event, None]

_web_allowed: set[str] = set()


class Call(NamedTuple):
    sent: dict[str, Any]
    args: dict[str, Any]
    refusal: str


def _prefill_message(partial: dict[str, Any]) -> dict[str, Any]:
    msg: dict[str, Any] = {"role": "assistant", "content": partial.get("content") or ""}
    if partial.get("thinking"):
        msg["reasoning_content"] = partial["thinking"]
    return msg


def _parse_args(call: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    raw = (call.get("function") or {}).get("arguments")
    try:
        parsed = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        return {"raw": raw}, True
    return (parsed if isinstance(parsed, dict) else {"raw": parsed}), False


def _step_record(thinking: str, thinking_sec: float, note: str = "") -> dict[str, Any]:
    return {"thinking": thinking.strip(), "thinking_sec": round(thinking_sec, 1), "note": note, "tools": []}


def _step_has_content(st: dict[str, Any]) -> bool:
    return bool(st.get("thinking") or st.get("note") or st.get("tools"))


def _joined(parts: list[str], last: str, separator: str) -> str:
    last = last.strip()
    return separator.join([*parts, last] if last else parts).strip()


class StepStream:
    def __init__(self) -> None:
        self.thinking = ""
        self.content = ""
        self.finish_reason: str | None = None
        self.tool_calls: list[dict[str, Any]] = []
        self.pieces = 0
        self.first_piece_at = 0.0
        self.thought_from: float | None = None
        self.thought_until = 0.0

    @property
    def thinking_sec(self) -> float:
        return 0.0 if self.thought_from is None else self.thought_until - self.thought_from

    @property
    def gen_sec(self) -> float:
        return time.monotonic() - self.first_piece_at if self.pieces else 0.0

    def _count_piece(self) -> None:
        self.pieces += 1
        self.first_piece_at = self.first_piece_at or time.monotonic()

    def add(self, ev: dict[str, Any]) -> runs.Event | None:
        kind = ev["type"]
        if kind == "prompt_progress":
            return kind, {key: ev[key] for key in ("processed", "total", "cache")}
        if kind == "tool_call_delta":
            self._count_piece()
            return kind, {"name": ev["name"]}
        if kind == "content_delta":
            self._count_piece()
            self.content += ev["text"]
            return kind, {"text": ev["text"]}
        if kind == "thinking_delta":
            self._count_piece()
            self.thought_until = time.monotonic()
            if self.thought_from is None:
                self.thought_from = self.thought_until
            self.thinking += ev["text"]
            return kind, {"text": ev["text"]}
        return None

    def end(self, ev: dict[str, Any]) -> None:
        self.thinking = ev.get("raw_thinking", ev["thinking"])
        self.content = ev.get("raw_content", ev["content"])
        self.finish_reason = ev.get("finish_reason")
        self.tool_calls = ev["tool_calls"]


class AgentTurn:
    def __init__(
        self,
        run: runs.Run,
        *,
        llm_messages: list[dict[str, Any]],
        tool_schemas: list[dict[str, Any]],
        tool_context: dict[str, Any],
        gen: dict[str, Any],
        step_limit: int,
        n_ctx: int = 0,
        image_token_count: int = 0,
        continuation: dict[str, Any] | None = None,
    ) -> None:
        self.run = run
        self.llm_messages = llm_messages
        self.tool_schemas = tool_schemas
        self.tool_context = tool_context
        self.gen = gen
        self.n_ctx = n_ctx
        self.image_token_count = image_token_count
        self.trimmed = history.trimmed_keys(run.conv_id)

        before = continuation or {}
        self.turn_messages: list[dict[str, Any]] = list(before.get("turn_messages") or [])
        self.thinking_parts: list[str] = list(before.get("thinking_parts") or [])
        self.content_parts: list[str] = list(before.get("content_parts") or [])
        self.tool_events: list[dict[str, Any]] = list(before.get("tool_events") or [])
        self.steps: list[dict[str, Any]] = list(before.get("steps") or [])
        self.thinking_sec = float(before.get("thinking_sec") or 0.0)
        self.totals = {"tokens": 0, "gen_sec": 0.0, "wall_sec": 0.0, **(before.get("run") or {})}
        if before.get("untrusted_input"):
            tool_context["untrusted_input"] = True
        if any(event_read_private_files(event) for event in self.tool_events):
            tool_context["private_input"] = True

        self.unfinished: dict[str, Any] | None = before.get("partial")
        self.stream: StepStream | None = None
        self.open_step: dict[str, Any] = {}
        self.pending_calls: list[dict[str, Any]] = []
        self.step = int(before.get("step") or 0)
        self.end_step = max(self.step + 1, step_limit)
        self.finished = False
        self.stop_reason: str | None = None
        self.last_metrics: dict[str, Any] = {"model": get_runtime_config()["model_alias"]}
        self.wall_from = time.monotonic() - self.totals["wall_sec"]

    async def events(self) -> Events:
        with activity.running_chat():
            try:
                await self._save("interrupted")
                while not self.finished:
                    async for event in self._take_step():
                        yield event
                metrics = await self._save(self.stop_reason)
            except (Exception, asyncio.CancelledError) as exc:
                stopped = isinstance(exc, asyncio.CancelledError)
                error = "" if stopped else str(exc) or type(exc).__name__
                self.stop_reason = "stopped" if stopped else "error"
                self._close_pending_calls()
                metrics = await self._save(self.stop_reason, error)
                if error:
                    yield ("error", {"message": error})
            yield ("metrics", metrics)
            yield (
                "done",
                {
                    "message_id": self.run.message_id,
                    "metrics": metrics,
                    "truncated": self.stop_reason is not None,
                    "stop_reason": self.stop_reason,
                },
            )

    async def _take_step(self) -> Events:
        status = "Thinking..." if self.gen["enable_thinking"] else "Generating..."
        yield ("status", {"text": status, "step": self.step + 1, "limit": self.end_step})
        async for event in self._stream_step():
            yield event

        stream, reply = self._close_stream()
        cut_off = stream.finish_reason == "length" and bool(stream.tool_calls)
        if stream.finish_reason == "length" and not cut_off:
            self.unfinished = reply
            self._finish("length")
            return

        thinking, content = reply["thinking"].strip(), reply["content"].strip()
        if thinking:
            self.thinking_parts.append(thinking)
        if not stream.tool_calls:
            if content:
                self.content_parts.append(content)
            self.steps.append(_step_record(thinking, reply["thinking_sec"]))
            self._finish(None)
            return

        self.open_step = _step_record(thinking, reply["thinking_sec"], content)
        note = content
        for call in self._announce_calls(stream.tool_calls, cut_off, thinking, content):
            async for event in self._run_call(call, note):
                yield event
            note = ""
        self.steps.append(self.open_step)
        self.step += 1
        if cut_off:
            self._finish("length")
        elif self.step >= self.end_step:
            self.step = 0
            self._finish("max_tool_steps")
        else:
            await self._save("interrupted")

    def _finish(self, reason: str | None) -> None:
        self.finished = True
        self.stop_reason = reason

    async def _stream_step(self) -> Events:
        messages = await history.fit_to_context(
            self.llm_messages + self.turn_messages, self.tool_schemas, self.n_ctx, self.trimmed, self.image_token_count
        )
        if self.unfinished:
            messages = messages + [_prefill_message(self.unfinished)]
        self.stream = StepStream()
        saved_at = time.monotonic()
        async for ev in stream_chat_completion(
            messages,
            tools=self.tool_schemas or None,
            continue_final_message=bool(self.unfinished),
            **self.gen,
        ):
            activity.touch()
            if ev["type"] == "completion_end":
                self.stream.end(ev)
                self.last_metrics = {**self.last_metrics, **ev["metrics"]}
                continue
            event = self.stream.add(ev)
            if event:
                yield event
            if time.monotonic() - saved_at >= CHECKPOINT_SECONDS:
                await self._save("interrupted")
                saved_at = time.monotonic()

    def _reply_so_far(self) -> dict[str, Any]:
        before = self.unfinished or {}
        return {
            "thinking": (before.get("thinking") or "") + self.stream.thinking,
            "content": (before.get("content") or "") + self.stream.content,
            "thinking_sec": float(before.get("thinking_sec") or 0.0) + self.stream.thinking_sec,
        }

    def _close_stream(self) -> tuple[StepStream, dict[str, Any]]:
        stream, reply = self.stream, self._reply_so_far()
        self.stream = self.unfinished = None
        self.thinking_sec += stream.thinking_sec
        self.totals["tokens"] += int(self.last_metrics.get("completion_tokens") or 0)
        self.totals["gen_sec"] += float(self.last_metrics.get("gen_sec") or 0.0)
        return stream, reply

    def _announce_calls(
        self, tool_calls: list[dict[str, Any]], cut_off: bool, thinking: str, content: str
    ) -> list[Call]:
        calls = []
        for tool_call in tool_calls:
            function = tool_call.get("function") or {}
            args, invalid = ({}, False) if cut_off else _parse_args(tool_call)
            refusal = TOOL_CALL_CUT_OFF if cut_off else TOOL_ARGS_INVALID if invalid else ""
            raw_args = json.dumps(args, ensure_ascii=False) if refusal else function.get("arguments") or "{}"
            sent = {**tool_call, "function": {"name": function.get("name", ""), "arguments": raw_args}}
            calls.append(Call(sent, args, refusal))
        self.pending_calls = [call.sent for call in calls]
        message: dict[str, Any] = {
            "role": "assistant",
            "content": content or None,
            "tool_calls": list(self.pending_calls),
        }
        if thinking:
            message["reasoning_content"] = thinking
        self.turn_messages.append(message)
        return calls

    async def _run_call(self, call: Call, note: str) -> Events:
        name = call.sent["function"]["name"]
        yield ("status", {"text": f"Running tool: {name}...", "step": self.step + 1})
        yield ("tool_call", {"id": call.sent["id"], "name": name, "arguments": call.args, "note": note})
        result = call.refusal
        private = False
        if not result and self._must_ask(name):
            asked = str(call.args.get("query" if name == "web_search" else "url") or "")
            yield ("web_request", {"id": call.sent["id"], "name": name, "target": asked})
            answer = await self.run.ask(call.sent["id"], ASK_SECONDS)
            yield ("web_answer", {"id": call.sent["id"], "answer": answer or "no"})
            if answer == "chat":
                _web_allowed.add(self.run.conv_id)
            if answer not in ("once", "chat"):
                result = WEB_REFUSED
        if not result:
            private = is_enabled(name, self.tool_context["enabled_tools"]) and reads_private_files(name)
            result = await execute_tool(name, call.args, self.tool_context)
            if harness_settings.taints(name):
                self.tool_context["untrusted_input"] = True
            if private:
                self.tool_context["private_input"] = True
        self.pending_calls.pop(0)
        record = self._add_tool_result(call.sent, call.args, result, note, private)
        for event in self.tool_context.pop("events", []):
            yield event
        yield ("tool_result", record)

    def _must_ask(self, name: str) -> bool:
        return (
            name in WEB_TOOLS
            and bool(self.tool_context.get("private_input"))
            and self.run.conv_id not in _web_allowed
            and is_enabled(name, self.tool_context["enabled_tools"])
        )

    def _add_tool_result(
        self, call: dict[str, Any], args: dict[str, Any], result: str, note: str = "", private: bool = False
    ) -> dict[str, Any]:
        record = {"id": call["id"], "name": call["function"]["name"], "arguments": args, "result": result, "private": private}
        if note:
            record["note"] = note
        self.tool_events.append(record)
        self.open_step["tools"].append(call["id"])
        self.turn_messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
        return record

    def _close_pending_calls(self) -> None:
        if not self.pending_calls:
            return
        for call in self.pending_calls:
            self._add_tool_result(call, _parse_args(call)[0], TOOL_CALL_STOPPED)
        self.pending_calls = []
        self.steps.append(self.open_step)
        self.step = 0

    async def _save(self, reason: str | None, error: str = "") -> dict[str, Any]:
        partial = self._unfinished_reply()
        stats = self._run_stats()
        thinking_sec = self.thinking_sec + (self.stream.thinking_sec if self.stream else 0.0)
        shown = partial or {"thinking": "", "content": "", "thinking_sec": 0.0}
        metrics = {**self.last_metrics, "truncated": bool(reason)}
        if thinking_sec:
            metrics["thinking_sec"] = round(thinking_sec, 1)
        if reason:
            metrics["stop_reason"] = reason
        if error:
            metrics["error"] = error
        metrics["run"] = {
            "tokens": stats["tokens"],
            "gen_sec": round(stats["gen_sec"], 2),
            "wall_sec": round(stats["wall_sec"], 1),
        }
        steps = [*self.steps, _step_record(shown["thinking"], shown["thinking_sec"])]
        fields = {
            "content": _joined(self.content_parts, shown["content"], "\n\n"),
            "thinking": _joined(self.thinking_parts, shown["thinking"], THOUGHT_BREAK),
            "tool_events": self.tool_events,
            "metrics": {**metrics, "steps": [step for step in steps if _step_has_content(step)]},
            "continuation": self._continuation(reason, partial, thinking_sec, stats) if reason else None,
        }
        if self.run.message_id:
            await db.update_message(self.run.conv_id, self.run.message_id, **fields)
        else:
            self.run.message_id = (await db.add_message(self.run.conv_id, "assistant", **fields))["id"]
        return metrics

    def _unfinished_reply(self) -> dict[str, Any] | None:
        if self.stream is None:
            return self.unfinished
        reply = self._reply_so_far()
        return reply if reply["thinking"].strip() or reply["content"].strip() else None

    def _run_stats(self) -> dict[str, Any]:
        stream = self.stream or StepStream()
        return {
            **self.totals,
            "tokens": self.totals["tokens"] + stream.pieces,
            "gen_sec": self.totals["gen_sec"] + stream.gen_sec,
            "wall_sec": time.monotonic() - self.wall_from,
        }

    def _continuation(
        self, reason: str, partial: dict[str, Any] | None, thinking_sec: float, stats: dict[str, Any]
    ) -> dict[str, Any]:
        return {
            "reason": reason,
            "turn_messages": self.turn_messages,
            "thinking_parts": self.thinking_parts,
            "content_parts": self.content_parts,
            "tool_events": self.tool_events,
            "partial": partial,
            "step": self.step,
            "thinking_sec": thinking_sec,
            "untrusted_input": bool(self.tool_context.get("untrusted_input")),
            "steps": self.steps,
            "run": stats,
        }
