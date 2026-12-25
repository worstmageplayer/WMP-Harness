import asyncio
import json
import logging
import platform
import re
import shutil
from collections import Counter
from pathlib import Path
from typing import Any

import psutil

from . import database as db
from . import harness_settings, sandbox
from .config import DATA_DIR, PRESETS, get_env, get_runtime_config
from .docker_control import estimate_max_context, get_container_status, get_models_catalog, resolve_models_dir
from .llm_client import get_llama_status
from .system_monitor import get_gpu_telemetry, get_telemetry

logger = logging.getLogger(__name__)

GUIDE_PATH = Path(__file__).parent / "docs" / "harness-guide.md"

_INDEX_WORDS = {"", "index", "topics", "topic", "list", "all", "help", "contents", "toc"}
_STOPWORDS = {
    "the", "and", "for", "how", "what", "does", "can", "you", "use", "with", "this", "that",
    "are", "why", "when", "where", "which", "about", "into", "from", "there", "work", "works",
    "harness", "wmp", "button", "buttons", "mean", "means", "doing", "thing",
}


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def load_sections(path: Path | None = None) -> list[dict[str, str]]:
    text = (path or GUIDE_PATH).read_text(encoding="utf-8")
    sections: list[dict[str, str]] = []
    current: dict[str, Any] | None = None
    for line in text.splitlines():
        if line.startswith("## "):
            if current:
                sections.append(_finish(current))
            title = line[3:].strip()
            current = {"title": title, "slug": _slug(title), "lines": []}
        elif current is not None:
            current["lines"].append(line)
    if current:
        sections.append(_finish(current))
    return sections


def _finish(section: dict[str, Any]) -> dict[str, str]:
    body = "\n".join(section["lines"]).strip()
    first = next((ln.strip() for ln in body.splitlines() if ln.strip()), "")
    summary = re.split(r"(?<=[.:])\s", first, maxsplit=1)[0]
    return {"title": section["title"], "slug": section["slug"], "body": body, "summary": summary}


def topic_slugs(path: Path | None = None) -> list[str]:
    try:
        return [s["slug"] for s in load_sections(path)]
    except OSError:
        return []


def _stem(word: str) -> str:
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9_]+", text.lower()) if len(w) >= 3 and w not in _STOPWORDS]


def _tokens(text: str) -> list[str]:
    return [_stem(w) for w in re.findall(r"[a-z0-9_]+", text.lower()) if len(w) >= 3]


def _score(section: dict[str, str], words: list[str]) -> float:
    head_tokens = set(_tokens(f"{section['title']} {section['slug']}"))
    body_counts = Counter(_tokens(section["body"]))
    score = 0.0
    for w in words:
        stem = _stem(w)
        if stem in head_tokens:
            score += 5
        score += min(body_counts.get(stem, 0), 5)
    return score


def _render(section: dict[str, str]) -> str:
    return f"## {section['title']}\n{section['body']}"


def _index(sections: list[dict[str, str]], note: str = "") -> str:
    lines = [note] if note else []
    lines.append("Topics (call harness_help with one of these):")
    lines.extend(f"- {s['slug']}: {s['summary']}" for s in sections)
    return "\n".join(lines)


def lookup(topic: str, path: Path | None = None) -> str:
    try:
        sections = load_sections(path)
    except OSError as exc:
        return f"Error: harness guide not found ({exc})."
    if not sections:
        return "Error: harness guide is empty."

    query = (topic or "").strip()
    key = _slug(query)
    if key in _INDEX_WORDS:
        return _index(sections)

    for s in sections:
        if key == s["slug"] or query.lower() == s["title"].lower():
            return _render(s)

    words = _words(query)
    ranked = sorted(((_score(s, words), i, s) for i, s in enumerate(sections)), key=lambda t: (-t[0], t[1]))
    best_score = ranked[0][0]
    if best_score <= 0:
        return _index(sections, f"No section matched '{query}'.")

    picked = [ranked[0][2]]
    if len(ranked) > 1 and ranked[1][0] >= best_score * 0.7:
        picked.append(ranked[1][2])
    others = ", ".join(s["slug"] for s in sections if s not in picked)
    return "\n\n".join(_render(s) for s in picked) + f"\n\nOther topics: {others}"


PARTS = ("overview", "presets", "system", "models", "sandbox", "all")


def _ok(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {"error": str(value)}


def _expose_host_paths(context: dict[str, Any] | None) -> bool:
    return bool(context and "repo_sandbox" in (context.get("enabled_tools") or []))


def _cpu_model() -> str | None:
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or None


def _disk(path: Path, include_path: bool = False) -> dict[str, Any]:
    try:
        usage = shutil.disk_usage(path)
    except OSError as exc:
        out: dict[str, Any] = {"error": str(exc)}
        if include_path:
            out["path"] = str(path)
        return out
    gb = 1024**3
    out = {"free_gb": round(usage.free / gb, 1), "total_gb": round(usage.total / gb, 1)}
    if include_path:
        out["path"] = str(path)
    return out


def _gpu_brief(gpu: dict[str, Any]) -> dict[str, Any]:
    if "error" in gpu:
        return {"available": False, "error": gpu["error"]}
    if not gpu.get("available"):
        return {"available": False}
    return {
        "name": gpu.get("name"),
        "vram_used_mib": gpu.get("vram_used_mib"),
        "vram_total_mib": gpu.get("vram_total_mib"),
        "util_pct": gpu.get("gpu_util_pct"),
        "temp_c": gpu.get("temp_c"),
    }


def _chat(context: dict[str, Any]) -> dict[str, Any]:
    preset = PRESETS.get(context.get("preset") or "", {})
    gen = context.get("gen") or {}
    out: dict[str, Any] = {
        "preset": context.get("preset_name") or preset.get("name", context.get("preset")),
        "thinking": gen.get("enable_thinking"),
        "thinking_level": gen.get("reasoning_effort"),
        "temperature": gen.get("temperature"),
        "top_p": gen.get("top_p"),
        "top_k": gen.get("top_k"),
        "min_p": gen.get("min_p"),
        "presence_penalty": gen.get("presence_penalty"),
        "max_output_tokens": gen.get("max_tokens") or "no limit",
        "tool_steps": context.get("step_limit"),
        "enabled_tools": context.get("enabled_tools") or [],
        "compacted": context.get("compacted", False),
    }
    if context.get("message_count") is not None:
        out["message_count"] = context["message_count"]
    return out


async def _overview(context: dict[str, Any] | None, include_hw: bool = True) -> dict[str, Any]:
    cfg = get_runtime_config()
    if include_hw:
        llama, docker, gpu, sb = await asyncio.gather(
            get_llama_status(),
            get_container_status(),
            get_gpu_telemetry(),
            asyncio.to_thread(sandbox.get_sandbox_summary),
            return_exceptions=True,
        )
        llama, docker, gpu, sb = _ok(llama), _ok(docker), _ok(gpu), _ok(sb)
    else:
        llama, docker = await asyncio.gather(
            get_llama_status(),
            get_container_status(),
            return_exceptions=True,
        )
        llama, docker = _ok(llama), _ok(docker)
        gpu, sb = {}, {}

    server_state = llama.get("state", "unknown")
    if server_state != "ready" and docker.get("state") in ("exited", "not_created", "created"):
        server_state = "offline"

    server_info: dict[str, Any] = {
        "state": server_state,
        "detail": llama.get("detail"),
        "container": docker.get("state"),
        "api_url": f"http://127.0.0.1:{cfg['llama_port']}/v1",
    }
    if "error" in llama:
        server_info["error"] = llama["error"]
    if "error" in docker:
        server_info["container_error"] = docker["error"]

    result: dict[str, Any] = {
        "server": server_info,
        "model": {
            "repo": cfg["model_repo"],
            "name": cfg["model_alias"],
            "quant": cfg["model_quant"],
            "context_size": cfg["ctx_size"],
            "loaded_context": llama.get("n_ctx"),
            "vram_headroom_mib": cfg["vram_fit_target_mib"],
            "cpu_threads": cfg["cpu_threads"],
            "stop_when_idle_minutes": cfg["idle_stop_minutes"],
            "extra_args": cfg["llama_extra_args"],
            "hf_token_configured": bool(get_env("HF_TOKEN", "").strip()),
        },
    }
    if include_hw:
        mem = psutil.virtual_memory()
        sb_info: dict[str, Any] = {
            "bwrap_available": sb.get("bwrap_available"),
            "readable_folders": sb.get("allowed_dir_count"),
            "workbenches": sb.get("workbench_count"),
        }
        if "error" in sb:
            sb_info["error"] = sb["error"]
        result["gpu"] = _gpu_brief(gpu)
        result["memory"] = {
            "ram_used_gb": round(mem.used / (1024**3), 1),
            "ram_total_gb": round(mem.total / (1024**3), 1),
        }
        result["sandbox"] = sb_info
    if context:
        result["this_chat"] = _chat(context)
    return result


async def _system(include_paths: bool = False) -> dict[str, Any]:
    telemetry = _ok((await asyncio.gather(get_telemetry(), return_exceptions=True))[0])
    cpu = telemetry.get("cpu") or {}
    ram = telemetry.get("ram") or {}
    swap = telemetry.get("swap") or {}
    gpu = telemetry.get("gpu") or {}
    gpu_out = _gpu_brief(gpu)
    if gpu.get("available"):
        gpu_out.update({"power_w": gpu.get("power_w"), "power_limit_w": gpu.get("power_limit_w")})
    out: dict[str, Any] = {
        "os": f"{platform.system()} {platform.release()}",
        "cpu": {
            "model": _cpu_model(),
            "cores_physical": cpu.get("cores_physical"),
            "cores_logical": cpu.get("cores_logical"),
            "max_mhz": cpu.get("freq_max_mhz"),
            "use_pct": cpu.get("total_pct"),
            "load_avg": cpu.get("load_avg"),
        },
        "ram": {k: ram.get(k) for k in ("total_gb", "used_gb", "available_gb", "percent")},
        "swap": {k: swap.get(k) for k in ("total_gb", "used_gb", "percent")},
        "gpu": gpu_out,
        "disk": {
            "models": _disk(resolve_models_dir(), include_path=include_paths),
            "data": _disk(DATA_DIR, include_path=include_paths),
        },
    }
    if "error" in telemetry:
        out["error"] = telemetry["error"]
    return out


async def _models(include_paths: bool = False) -> dict[str, Any]:
    catalog, fit = await asyncio.gather(
        asyncio.to_thread(get_models_catalog),
        estimate_max_context(),
        return_exceptions=True,
    )
    catalog, fit = _ok(catalog), _ok(fit)
    repos = []
    for repo in catalog.get("repos") or []:
        quants = [
            {
                "quant": q.get("id"),
                "downloaded": bool(q.get("downloaded")),
                "complete": bool(q.get("complete")),
                "size_gb": q.get("size_gb") or None,
                "est_gb": q.get("est_gb"),
                "active": bool(q.get("active")),
            }
            for q in repo.get("quants") or []
        ]
        repos.append(
            {
                "repo": repo.get("repo"),
                "name": repo.get("alias"),
                "active": bool(repo.get("active")),
                "downloaded_gb": repo.get("total_size_gb"),
                "quants": quants,
            }
        )
    max_ctx: dict[str, Any] = {
        "max_fit_ctx": fit.get("max_fit_ctx"),
        "limiting_factor": fit.get("limiting_factor"),
        "quant_est_gb": fit.get("quant_est_gb"),
        "summary": fit.get("summary"),
    }
    if "error" in fit:
        max_ctx["error"] = fit["error"]
    out: dict[str, Any] = {
        "active": {"repo": catalog.get("model_repo"), "quant": catalog.get("active_quant")},
        "library": repos,
        "max_context_estimate": max_ctx,
    }
    if include_paths:
        out["models_dir"] = catalog.get("models_dir")
    if "error" in catalog:
        out["error"] = catalog["error"]
    return out


def _sandbox_sync(include_paths: bool = False) -> dict[str, Any]:
    st = sandbox.get_sandbox_status()
    bwrap = st.get("bwrap") or {}
    readable_folders = []
    for d in st.get("allowed_dirs") or []:
        item: dict[str, Any] = {"risk": d.get("risk"), "exists": d.get("exists")}
        if include_paths:
            item["path"] = d.get("path")
        readable_folders.append(item)

    repos = []
    for r in st.get("repos") or []:
        item = {
            "name": r.get("name"),
            "branch": r.get("branch"),
            "uncommitted_changes": r.get("dirty"),
            "workbenches": r.get("active_workbenches"),
        }
        if include_paths:
            item["path"] = r.get("path")
        repos.append(item)

    workbenches = []
    for w in st.get("workbenches") or []:
        item = {
            "name": w.get("name"),
            "branch": w.get("agent_branch"),
            "target_branch": w.get("target_branch"),
            "commits_ahead": w.get("commits_ahead"),
            "uncommitted_changes": w.get("dirty"),
            "ready_for_review": bool(w.get("commits_ahead")) and not w.get("dirty"),
            "stale": w.get("stale"),
            "size_mb": w.get("size_mb"),
        }
        if include_paths:
            item["source_repo"] = w.get("source_repo")
        workbenches.append(item)

    return {
        "bwrap": {"available": bwrap.get("available"), "version": bwrap.get("version"), "reason": bwrap.get("reason")},
        "readable_folders": readable_folders,
        "repos": repos,
        "workbenches": workbenches,
        "disk_mb": {"used": st.get("workbench_size_mb"), "max": st.get("max_workbench_mb")},
        "prune_after_days": st.get("prune_days"),
    }


async def _sandbox(include_paths: bool = False) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(_sandbox_sync, include_paths)
    except Exception as exc:
        logger.exception("Couldn't read the sandbox state")
        return {"error": str(exc)}


async def _presets() -> dict[str, Any]:
    try:
        presets = await harness_settings.all_presets()
        default_id = await db.get_app_setting("default_preset", "thinking")
    except Exception as exc:
        logger.exception("Couldn't read the presets")
        return {"error": str(exc)}
    items = []
    for p in presets.values():
        items.append(
            {
                "name": harness_settings.preset_label(p),
                "custom": bool(p.get("custom")),
                "thinking": p.get("enable_thinking"),
                "thinking_level": p.get("reasoning_effort"),
                "temperature": p.get("temperature"),
                "top_p": p.get("top_p"),
                "top_k": p.get("top_k"),
                "min_p": p.get("min_p"),
                "presence_penalty": p.get("presence_penalty"),
                "max_output_tokens": p.get("max_tokens") or "no limit",
                "tool_steps": p.get("max_tool_steps"),
                "tools": [harness_settings.TOOL_GROUP_NAMES.get(t, t) for t in p.get("default_tools") or []],
            }
        )
    default = presets.get(default_id) or {}
    return {"for_new_chats": harness_settings.preset_label(default) or default_id, "presets": items}


async def status(part: str = "overview", context: dict[str, Any] | None = None) -> dict[str, Any]:
    key = (part or "overview").strip().lower()
    if key not in PARTS:
        key = "overview"
    include_paths = _expose_host_paths(context)
    if key == "overview":
        return await _overview(context)
    if key == "presets":
        return await _presets()
    if key == "system":
        return await _system(include_paths)
    if key == "models":
        return await _models(include_paths)
    if key == "sandbox":
        return await _sandbox(include_paths)
    overview, presets, system, models, sb = await asyncio.gather(
        _overview(context, include_hw=False),
        _presets(),
        _system(include_paths),
        _models(include_paths),
        _sandbox(include_paths),
    )
    return {**overview, "presets": presets, "system": system, "models": models, "sandbox": sb}


async def status_text(part: str = "overview", context: dict[str, Any] | None = None) -> str:
    return json.dumps(await status(part, context), ensure_ascii=False)
