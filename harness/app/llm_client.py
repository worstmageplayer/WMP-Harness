import asyncio
import json
import re
import time
from typing import Any, AsyncGenerator

import httpx

from .config import THINKING_LEVELS, get_runtime_config


class ThinkTagSplitter:
    OPEN_TAG = "<think>"
    CLOSE_TAG = "</think>"

    def __init__(self) -> None:
        self._stage = "start"
        self._buf = ""

    def answer_only(self) -> None:
        if self._stage == "start":
            self._stage = "content"

    def feed(self, text: str) -> list[tuple[str, str]]:
        self._buf += text
        if self._stage == "start":
            lead = self._buf.lstrip()
            if self.OPEN_TAG.startswith(lead[: len(self.OPEN_TAG)]) and len(lead) < len(self.OPEN_TAG):
                return []
            self._stage = "content"
            if lead.startswith(self.OPEN_TAG):
                self._stage = "thinking"
                self._buf = lead[len(self.OPEN_TAG) :]

        out: list[tuple[str, str]] = []
        if self._stage == "thinking":
            thought, closed, rest = self._buf.partition(self.CLOSE_TAG)
            if closed:
                self._stage = "content"
            else:
                held = self._unfinished_tag(thought)
                thought, rest = thought[: len(thought) - held], thought[len(thought) - held :]
            self._buf = rest
            out.append(("thinking", thought))
        if self._stage == "content":
            out.append(("content", self._buf))
            self._buf = ""
        return [piece for piece in out if piece[1]]

    def _unfinished_tag(self, text: str) -> int:
        longest = min(len(text), len(self.CLOSE_TAG) - 1)
        return next((k for k in range(longest, 0, -1) if text.endswith(self.CLOSE_TAG[:k])), 0)

    def flush(self) -> list[tuple[str, str]]:
        rest, self._buf = self._buf, ""
        return [("thinking" if self._stage == "thinking" else "content", rest)] if rest else []


def drop_leading_thoughts(text: str) -> str:
    return re.sub(r"^\s*<think>[\s\S]*?</think>", "", text).strip()


def _auth() -> dict[str, str]:
    key = get_runtime_config()["llama_api_key"]
    return {"Authorization": f"Bearer {key}"} if key else {}


def _refused(status: int, body: str) -> str:
    if status == 401:
        return "llama-server was started with another API key. Restart the model in the Model tab."
    return f"llama-server error ({status}): {body[:500]}"


def template_thinking_levels(template: str) -> list[str]:
    if "reasoning_effort" not in template:
        return []
    checks = re.findall(r"reasoning_effort\s+not\s+in\s*[(\[]([^)\]]*)[)\]]", template)
    checks += re.findall(r"reasoning_effort\s*==\s*(['\"][a-z]+['\"])", template)
    named = set(re.findall(r"['\"]([a-z]+)['\"]", " ".join(checks)))
    return [level for level in THINKING_LEVELS if level in named]


def nearest_effort(wanted: str | None, levels: list[str]) -> str | None:
    if not wanted or not levels:
        return None
    rank = THINKING_LEVELS.index
    return min(levels, key=lambda level: (abs(rank(level) - rank(wanted)), -rank(level)))


async def get_llama_status() -> dict[str, Any]:
    cfg = get_runtime_config()
    llama_base_url = cfg["llama_base_url"]
    model_alias = cfg["model_alias"]
    info: dict[str, Any] = {
        "state": "offline",
        "detail": "Cannot reach llama-server yet.",
        "model": model_alias,
        "n_ctx": None,
        "vision": False,
        "thinking_levels": [],
        "slots_idle": None,
        "slots_processing": None,
    }
    try:
        async with httpx.AsyncClient(timeout=2.5, headers=_auth()) as client:
            health = await client.get(f"{llama_base_url}/health")
            if health.status_code == 200:
                data = health.json()
                status_str = data.get("status", "ok")
                if status_str == "ok":
                    info["state"] = "ready"
                    info["detail"] = "Model loaded and ready."
                else:
                    info["state"] = "loading"
                    info["detail"] = f"Server status: {status_str}"
                info["slots_idle"] = data.get("slots_idle")
                info["slots_processing"] = data.get("slots_processing")
            elif health.status_code == 503:
                info["state"] = "loading"
                info["detail"] = "Downloading or loading model weights into GPU/RAM..."
            else:
                info["state"] = "loading"
                info["detail"] = f"llama-server returned HTTP {health.status_code}"

            if info["state"] == "ready":
                try:
                    props_resp = await client.get(f"{llama_base_url}/props")
                    if props_resp.status_code == 200:
                        props = props_resp.json()
                        gen = props.get("default_generation_settings", {})
                        info["n_ctx"] = gen.get("n_ctx")
                        info["vision"] = bool((props.get("modalities") or {}).get("vision"))
                        info["thinking_levels"] = template_thinking_levels(str(props.get("chat_template") or ""))
                        if props.get("model_alias"):
                            info["model"] = props["model_alias"]
                except Exception:
                    pass
    except httpx.ConnectError:
        info["state"] = "loading"
        info["detail"] = "Waiting for llama-server container (downloading model on first start)..."
    except Exception as exc:
        info["state"] = "offline"
        info["detail"] = str(exc)
    return info


_BUSY = "llamacpp:requests_processing"
_TOKENS = ("llamacpp:prompt_tokens_total", "llamacpp:tokens_predicted_total")


async def get_llama_usage() -> dict[str, Any] | None:
    base_url = get_runtime_config()["llama_base_url"]
    try:
        async with httpx.AsyncClient(timeout=2.5, headers=_auth()) as client:
            resp = await client.get(f"{base_url}/metrics")
        values = {
            parts[0]: float(parts[1]) for parts in map(str.split, resp.text.splitlines()) if len(parts) == 2 and parts[0] in (_BUSY, *_TOKENS)
        }
    except (httpx.HTTPError, ValueError):
        return None
    if resp.status_code != 200 or not values:
        return None
    return {"busy": values.get(_BUSY, 0) > 0, "tokens": int(sum(values.get(name, 0) for name in _TOKENS))}


async def stream_chat_completion(
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]] | None = None,
    temperature: float = 1.0,
    top_p: float = 0.95,
    top_k: int = 20,
    min_p: float = 0.01,
    presence_penalty: float = 0.0,
    max_tokens: int | None = None,
    enable_thinking: bool = True,
    reasoning_effort: str | None = None,
    continue_final_message: bool = False,
) -> AsyncGenerator[dict[str, Any], None]:
    """
    Streams normalized events from llama-server /v1/chat/completions:
      - {"type": "thinking_delta", "text": "..."}
      - {"type": "content_delta", "text": "..."}
      - {"type": "tool_call_delta", "name": "..."}  (one per streamed piece of tool-call arguments)
      - {"type": "prompt_progress", "processed": n, "total": n, "cache": n}
      - {"type": "completion_end", "content": "...", "thinking": "...", "raw_content": "...",
         "raw_thinking": "...", "finish_reason": "...", "tool_calls": [...], "metrics": {...}}
    """
    cfg = get_runtime_config()
    llama_base_url = cfg["llama_base_url"]
    model_alias = cfg["model_alias"]
    payload: dict[str, Any] = {
        "model": model_alias,
        "messages": messages,
        "stream": True,
        "stream_options": {"include_usage": True},
        "temperature": temperature,
        "top_p": top_p,
        "top_k": top_k,
        "min_p": min_p,
        "presence_penalty": presence_penalty,
        "chat_template_kwargs": {"enable_thinking": enable_thinking},
        "return_progress": True,
    }
    if enable_thinking and reasoning_effort:
        payload["chat_template_kwargs"]["reasoning_effort"] = reasoning_effort
    if max_tokens is not None and max_tokens > 0:
        payload["max_tokens"] = max_tokens
    if continue_final_message:
        payload["continue_final_message"] = True
        payload["add_generation_prompt"] = False
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    t_start = time.perf_counter()
    t_first_token: float | None = None

    full_thinking: list[str] = []
    full_content: list[str] = []
    tool_calls_by_idx: dict[int, dict[str, Any]] = {}
    usage: dict[str, Any] = {}
    timings: dict[str, Any] = {}
    finish_reason: str | None = None
    ended = False
    splitter = ThinkTagSplitter()

    timeout = httpx.Timeout(connect=10.0, read=None, write=30.0, pool=10.0)
    async with httpx.AsyncClient(timeout=timeout, headers=_auth()) as client:
        async with client.stream(
            "POST",
            f"{llama_base_url}/v1/chat/completions",
            json=payload,
        ) as resp:
            if resp.status_code != 200:
                err_body = (await resp.aread()).decode("utf-8", errors="replace")
                raise RuntimeError(_refused(resp.status_code, err_body))

            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    ended = True
                    break
                try:
                    chunk = json.loads(data_str)
                except json.JSONDecodeError:
                    continue

                if chunk.get("error"):
                    err = chunk["error"]
                    detail = err.get("message") if isinstance(err, dict) else str(err)
                    raise RuntimeError(f"llama-server error: {detail or 'unknown error'}")

                if chunk.get("usage"):
                    usage = chunk["usage"]
                if chunk.get("timings"):
                    timings = chunk["timings"]
                progress = chunk.get("prompt_progress")
                if isinstance(progress, dict) and t_first_token is None:
                    yield {
                        "type": "prompt_progress",
                        "processed": int(progress.get("processed") or 0),
                        "total": int(progress.get("total") or 0),
                        "cache": int(progress.get("cache") or 0),
                    }

                choices = chunk.get("choices") or []
                if not choices:
                    continue
                if choices[0].get("finish_reason"):
                    finish_reason = choices[0]["finish_reason"]
                delta = choices[0].get("delta") or {}

                # 1. Native reasoning_content field (llama.cpp --jinja thinking models)
                reasoning_piece = delta.get("reasoning_content")
                if reasoning_piece:
                    if t_first_token is None:
                        t_first_token = time.perf_counter()
                    splitter.answer_only()
                    full_thinking.append(reasoning_piece)
                    yield {"type": "thinking_delta", "text": reasoning_piece}

                # 2. Content field (also handle inline <think>...</think> if emitted)
                content_piece = delta.get("content")
                if content_piece:
                    if t_first_token is None:
                        t_first_token = time.perf_counter()
                    for kind, piece in splitter.feed(content_piece):
                        if kind == "thinking":
                            full_thinking.append(piece)
                            yield {"type": "thinking_delta", "text": piece}
                        else:
                            full_content.append(piece)
                            yield {"type": "content_delta", "text": piece}

                # 3. Tool calls delta assembly
                for tc in delta.get("tool_calls") or []:
                    idx = int(tc.get("index", 0))
                    entry = tool_calls_by_idx.setdefault(
                        idx,
                        {
                            "id": tc.get("id") or f"call_{idx}_{int(time.time()*1000)}",
                            "type": "function",
                            "function": {"name": "", "arguments": ""},
                        },
                    )
                    if tc.get("id"):
                        entry["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        entry["function"]["name"] += fn["name"]
                    if fn.get("arguments"):
                        if t_first_token is None:
                            t_first_token = time.perf_counter()
                        entry["function"]["arguments"] += fn["arguments"]
                        yield {"type": "tool_call_delta", "name": entry["function"]["name"]}

    for kind, piece in splitter.flush():
        if kind == "thinking":
            full_thinking.append(piece)
            yield {"type": "thinking_delta", "text": piece}
        else:
            full_content.append(piece)
            yield {"type": "content_delta", "text": piece}

    if not (ended or finish_reason):
        raise RuntimeError("The model server stopped in the middle of the reply")

    elapsed = max(time.perf_counter() - t_start, 0.001)
    ttft = (t_first_token - t_start) if t_first_token is not None else elapsed
    gen_time = max(elapsed - ttft, 0.001)

    prompt_tokens = timings.get("prompt_n") or usage.get("prompt_tokens") or 0
    completion_tokens = timings.get("predicted_n") or usage.get("completion_tokens") or 0
    gen_tps = timings.get("predicted_per_second") or (
        round(completion_tokens / gen_time, 1) if completion_tokens else 0.0
    )
    prompt_tps = timings.get("prompt_per_second") or (
        round(prompt_tokens / max(ttft, 0.001), 1) if prompt_tokens else 0.0
    )

    metrics = {
        "prompt_tokens": int(prompt_tokens),
        "cached_tokens": int(timings.get("cache_n") or 0),
        "completion_tokens": int(completion_tokens),
        "prompt_tps": round(float(prompt_tps), 1),
        "gen_tps": round(float(gen_tps), 1),
        "ttft_sec": round(ttft, 2),
        "elapsed_sec": round(elapsed, 2),
        "gen_sec": round(gen_time, 3),
        "model": model_alias,
    }

    assembled_calls = [tool_calls_by_idx[i] for i in sorted(tool_calls_by_idx.keys())]
    raw_content = "".join(full_content)
    raw_thinking = "".join(full_thinking)
    yield {
        "type": "completion_end",
        "content": raw_content.strip(),
        "thinking": raw_thinking.strip(),
        "raw_content": raw_content,
        "raw_thinking": raw_thinking,
        "finish_reason": finish_reason,
        "tool_calls": assembled_calls,
        "metrics": metrics,
    }


def estimate_token_count(text: str) -> int:
    """Deterministic fallback token estimator matching ~3.8 chars/token."""
    if not text:
        return 0
    return max(1, round(len(text) / 3.8))


async def tokenize_texts(texts: list[str]) -> tuple[list[int], bool]:
    """
    Tokenize multiple strings via llama-server POST /tokenize concurrently.
    Returns (counts, exact) where exact is True only if llama-server tokenized
    every non-empty string cleanly. Falls back to estimate_token_count on error.
    """
    if not texts:
        return [], True
    if all(not t for t in texts):
        return [0] * len(texts), True

    cfg = get_runtime_config()
    llama_base_url = cfg["llama_base_url"]
    sem = asyncio.Semaphore(8)
    counts = [0] * len(texts)
    server_failed = False

    async def _tok_one(client: httpx.AsyncClient, idx: int, text: str) -> bool:
        nonlocal server_failed
        if not text:
            counts[idx] = 0
            return True
        if not server_failed:
            async with sem:
                if not server_failed:
                    try:
                        resp = await client.post(
                            f"{llama_base_url}/tokenize",
                            json={"content": text, "add_special": False},
                        )
                        tokens = resp.json().get("tokens") if resp.status_code == 200 else None
                        if isinstance(tokens, list):
                            counts[idx] = len(tokens)
                            return True
                    except Exception:
                        pass
                    server_failed = True
        counts[idx] = estimate_token_count(text)
        return False

    try:
        async with httpx.AsyncClient(timeout=2.5, headers=_auth()) as client:
            results = await asyncio.gather(*(_tok_one(client, i, t) for i, t in enumerate(texts)))
        return counts, all(results)
    except Exception:
        return [estimate_token_count(t) for t in texts], False


async def chat_completion_once(
    messages: list[dict[str, Any]],
    *,
    temperature: float = 0.2,
    max_tokens: int = 4096,
    enable_thinking: bool = False,
    wait_seconds: float = 300.0,
    cut_off_error: str = "",
) -> str:
    """
    Run a single non-streaming completion against llama-server /v1/chat/completions.
    Raises RuntimeError if llama-server is unreachable or returns a non-200 status.
    """
    cfg = get_runtime_config()
    llama_base_url = cfg["llama_base_url"]
    model_alias = cfg["model_alias"]
    payload: dict[str, Any] = {
        "model": model_alias,
        "messages": messages,
        "stream": False,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "chat_template_kwargs": {"enable_thinking": enable_thinking},
    }

    timeout = httpx.Timeout(connect=5.0, read=wait_seconds, write=30.0, pool=10.0)
    try:
        async with httpx.AsyncClient(timeout=timeout, headers=_auth()) as client:
            resp = await client.post(f"{llama_base_url}/v1/chat/completions", json=payload)
    except httpx.ReadTimeout as exc:
        raise RuntimeError(f"The model didn't finish within {wait_seconds / 60:.0f} minutes") from exc
    except httpx.RequestError as exc:
        raise RuntimeError(f"llama-server is unreachable: {str(exc) or type(exc).__name__}") from exc

    if resp.status_code != 200:
        raise RuntimeError(_refused(resp.status_code, resp.text))

    try:
        data = resp.json()
    except ValueError as exc:
        raise RuntimeError("llama-server returned invalid JSON response.") from exc

    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError("llama-server returned no completion choices.")
    if cut_off_error and choices[0].get("finish_reason") == "length":
        raise RuntimeError(cut_off_error)

    msg = choices[0].get("message") or {}
    content = str(msg.get("content") or "").strip()
    return drop_leading_thoughts(content) or content
