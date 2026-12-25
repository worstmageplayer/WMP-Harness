import asyncio
import copy
import hashlib
import json
import re
from typing import Any

from . import database as db
from . import sandbox
from .config import PRESETS, THINKING_LEVELS, TOOL_GROUPS
from .docker_control import read_env_settings, write_env_settings

PARAM_KEYS = (
    "enable_thinking",
    "reasoning_effort",
    "temperature",
    "top_p",
    "top_k",
    "min_p",
    "presence_penalty",
    "max_tokens",
    "max_tool_steps",
)

NUMBERS: dict[str, tuple[str, str, float, float, type]] = {
    "temperature": ("temperature", "Temperature", 0.0, 1.5, float),
    "top_p": ("top_p", "Top-p", 0.05, 1.0, float),
    "top_k": ("top_k", "Top-k", 0, 200, int),
    "min_p": ("min_p", "Min-p", 0.0, 1.0, float),
    "presence_penalty": ("presence_penalty", "Presence penalty", 0.0, 2.0, float),
    "max_output": ("max_tokens", "Max output", 0, 131072, int),
    "tool_steps": ("max_tool_steps", "Tool steps", 1, 50, int),
}

IDLE_STOP_CHOICES = (0, 15, 30, 60)
TRUSTED_TOOLS = {
    "get_datetime",
    "harness_help",
    "harness_status",
    "get_settings",
    "change_settings",
    "save_preset",
}
PRESET_NAME_MAX = 16


def taints(tool_name: str) -> bool:
    return tool_name not in TRUSTED_TOOLS


def preset_label(preset: dict[str, Any]) -> str:
    return str(preset.get("name", ""))


def find_preset(presets: dict[str, dict[str, Any]], value: Any) -> dict[str, Any] | None:
    wanted = str(value).strip().lower()
    return next(
        (p for p in presets.values() if wanted in (p["id"], p["name"].lower())),
        None,
    )


class SettingError(ValueError):
    pass


async def custom_presets() -> dict[str, dict[str, Any]]:
    raw = await db.get_app_setting("custom_presets", {})
    return raw if isinstance(raw, dict) else {}


async def all_presets() -> dict[str, dict[str, Any]]:
    return {**PRESETS, **await custom_presets()}


async def get_preset(preset_id: str | None) -> dict[str, Any]:
    presets = await all_presets()
    return presets.get(preset_id or "", PRESETS["thinking"])


def preset_params(preset: dict[str, Any]) -> dict[str, Any]:
    out = {k: preset.get(k, PRESETS["thinking"][k]) for k in PARAM_KEYS}
    out["preset"] = preset["id"]
    out["enabled_tools"] = list(preset.get("default_tools") or [])
    return out


async def chat_snapshot(conv: dict[str, Any]) -> dict[str, Any]:
    preset = await get_preset(conv.get("preset"))
    snap = preset_params(preset)
    stored = conv.get("params") or {}
    for key in (*PARAM_KEYS, "preset", "enabled_tools"):
        if key in stored and stored[key] is not None:
            snap[key] = stored[key]
    snap["system_prompt"] = conv.get("system_prompt") or ""
    return snap


async def harness_snapshot() -> dict[str, Any]:
    env = read_env_settings()
    policy = await asyncio.to_thread(sandbox.load_policy)
    return {
        "default_preset": await db.get_app_setting("default_preset", "thinking"),
        "auto_titles": bool(await db.get_app_setting("auto_titles", True)),
        "idle_stop_minutes": int(env.get("IDLE_STOP_MINUTES") or 0),
        "sandbox_folders": list(policy.get("allowed_dirs") or []),
    }


async def save_chat_snapshot(conv_id: str, snap: dict[str, Any]) -> None:
    params = {k: snap.get(k, PRESETS["thinking"].get(k)) for k in (*PARAM_KEYS, "preset", "enabled_tools")}
    await db.update_conversation(
        conv_id,
        preset=snap["preset"],
        system_prompt=snap["system_prompt"],
        params=params,
        touch=False,
    )


async def write_harness(before: dict[str, Any], after: dict[str, Any]) -> None:
    for key in ("default_preset", "auto_titles"):
        if key in after and after[key] != before.get(key):
            await db.set_app_setting(key, after[key])
    if "idle_stop_minutes" in after and after["idle_stop_minutes"] != before.get("idle_stop_minutes"):
        await asyncio.to_thread(write_env_settings, {"IDLE_STOP_MINUTES": after["idle_stop_minutes"]})
    if "sandbox_folders" in after:
        old = set(before.get("sandbox_folders") or [])
        new = set(after["sandbox_folders"])
        for path in sorted(new - old):
            res = await asyncio.to_thread(sandbox.add_allowed_dir, path, False)
            if res.get("requires_confirm"):
                raise SettingError(f"{path} is a risky folder. Add it on the Sandbox page.")
            if not res.get("ok"):
                raise SettingError(f"Could not add {path}: {'; '.join(res.get('reasons') or [])}")
        for path in sorted(old - new):
            await asyncio.to_thread(sandbox.remove_allowed_dir, path)


def _fmt(value: Any) -> str:
    if isinstance(value, bool):
        return "On" if value else "Off"
    if value is None or value == "":
        return "None"
    if isinstance(value, float):
        return f"{value:g}"
    text = str(value)
    return text if len(text) <= 80 else text[:77] + "..."


def _bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("true", "on", "yes", "1", "enable", "enabled"):
        return True
    if text in ("false", "off", "no", "0", "disable", "disabled"):
        return False
    raise SettingError(f"Expected on or off, got {value!r}")


def _number(name: str, value: Any) -> Any:
    key, label, lo, hi, kind = NUMBERS[name]
    try:
        num = kind(float(value))
    except (TypeError, ValueError, OverflowError):
        raise SettingError(f"{label} must be a number")
    if not lo <= num <= hi:
        raise SettingError(f"{label} must be between {_fmt(lo)} and {_fmt(hi)}")
    return num


TOOL_GROUP_NAMES = {g["id"]: g["name"] for g in TOOL_GROUPS}


def setting_names(presets: dict[str, dict[str, Any]]) -> dict[str, str]:
    preset_ids = ", ".join(presets)
    groups = ", ".join(f"tools.{g}" for g in TOOL_GROUP_NAMES)
    return {
        "preset": f"this chat's preset, one of: {preset_ids}. Replaces all chat values below.",
        "thinking": "on or off",
        "thinking_level": f"how long to think, one of: {', '.join(THINKING_LEVELS)}. The nearest level the model supports is used",
        **{n: f"{v[1]}, {_fmt(v[2])} to {_fmt(v[3])}" for n, v in NUMBERS.items()},
        "system_prompt": "full new system prompt text for this chat",
        "tools.<group>": f"on or off, groups: {groups}",
        "default_preset": f"preset for new chats, one of: {preset_ids}",
        "auto_titles": "on or off, name new chats automatically",
        "idle_stop_minutes": "stop llama-server after this many idle minutes: 0, 15, 30 or 60",
        "sandbox_add_folder": "absolute folder path the repo sandbox may read",
        "sandbox_remove_folder": "folder path to remove from the sandbox",
    }


def _norm(raw_name: Any) -> str:
    return str(raw_name).strip().lower().replace("-", "_").replace(" ", "_")


async def plan_changes(
    conv: dict[str, Any] | None,
    changes: dict[str, Any],
    source: str = "user",
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]], list[str]]:
    presets = await all_presets()
    chat_before = await chat_snapshot(conv) if conv else None
    harness_before = await harness_snapshot()
    chat_after = copy.deepcopy(chat_before) if chat_before else None
    harness_after = copy.deepcopy(harness_before)
    items: list[dict[str, Any]] = []
    errors: list[str] = []

    def item(scope: str, name: str, label: str, old: Any, new: Any, confirm: bool, note: str = "", text: str = "") -> None:
        if old == new:
            return
        items.append(
            {
                "scope": scope,
                "name": name,
                "label": label,
                "old": _fmt(old),
                "new": _fmt(new),
                "confirm": confirm,
                "note": note,
                "text": text,
            }
        )

    ordered = sorted(changes.items(), key=lambda kv: _norm(kv[0]) != "preset")
    for raw_name, value in ordered:
        name = _norm(raw_name)
        try:
            if name in ("preset", "thinking", "thinking_level", "system_prompt") or name in NUMBERS or name.startswith("tools."):
                if chat_after is None:
                    raise SettingError("Chat settings need an open chat")
                if name == "preset":
                    match = find_preset(presets, value)
                    if not match:
                        raise SettingError(f"Unknown preset {value!r}")
                    old_prompt = chat_after["system_prompt"]
                    old_preset = presets.get(chat_after["preset"], {})
                    snapshot_before = copy.deepcopy(chat_after)
                    chat_after.update(preset_params(match))
                    if old_prompt.strip() == str(old_preset.get("system_prompt", "")).strip():
                        chat_after["system_prompt"] = match["system_prompt"]
                    old_label = preset_label(old_preset) or chat_before["preset"]
                    if old_preset.get("id") == match["id"] and snapshot_before != chat_after:
                        old_label = f"{old_label} (modified)"
                    item("chat", "preset", "Preset", old_label, preset_label(match), True)
                elif name == "thinking":
                    new = _bool(value)
                    item("chat", name, "Thinking", chat_after["enable_thinking"], new, False)
                    chat_after["enable_thinking"] = new
                elif name == "thinking_level":
                    new = str(value).strip().lower()
                    if new not in THINKING_LEVELS:
                        raise SettingError(f"Thinking level must be one of: {', '.join(THINKING_LEVELS)}")
                    item("chat", name, "Thinking level", chat_after["reasoning_effort"], new, False)
                    chat_after["reasoning_effort"] = new
                elif name == "system_prompt":
                    new = str(value).strip()
                    if not new:
                        raise SettingError("System prompt can't be empty")
                    item("chat", name, "System prompt", chat_after["system_prompt"], new, True, text=new)
                    chat_after["system_prompt"] = new
                elif name in NUMBERS:
                    key, label = NUMBERS[name][0], NUMBERS[name][1]
                    new = _number(name, value)
                    item("chat", name, label, chat_after[key], new, False)
                    chat_after[key] = new
                else:
                    gid = name.split(".", 1)[1]
                    if gid not in TOOL_GROUP_NAMES:
                        raise SettingError(f"Unknown tool group {gid!r}")
                    on = _bool(value)
                    tools = list(chat_after["enabled_tools"])
                    was = gid in tools
                    if on and not was:
                        tools.append(gid)
                    if not on and was:
                        tools.remove(gid)
                    item("chat", name, TOOL_GROUP_NAMES[gid], was, on, on)
                    chat_after["enabled_tools"] = tools
            elif name == "default_preset":
                match = find_preset(presets, value)
                if not match:
                    raise SettingError(f"Unknown preset {value!r}")
                old_name = preset_label(presets.get(harness_after["default_preset"], {})) or harness_after["default_preset"]
                item("harness", name, "Preset for new chats", old_name, preset_label(match), True)
                harness_after["default_preset"] = match["id"]
            elif name == "auto_titles":
                new = _bool(value)
                item("harness", name, "Auto chat titles", harness_after["auto_titles"], new, True)
                harness_after["auto_titles"] = new
            elif name == "idle_stop_minutes":
                try:
                    new = int(float(value))
                except (TypeError, ValueError, OverflowError):
                    raise SettingError("Idle stop must be 0, 15, 30 or 60 minutes")
                if new not in IDLE_STOP_CHOICES:
                    raise SettingError("Idle stop must be 0, 15, 30 or 60 minutes")
                fmt = lambda m: "Never" if m == 0 else f"{m} min"
                item("harness", name, "Stop when idle", fmt(harness_after[name]), fmt(new), True)
                harness_after[name] = new
            elif name in ("sandbox_add_folder", "sandbox_remove_folder"):
                if source == "model" and (chat_before is None or "repo_sandbox" not in chat_before["enabled_tools"]):
                    raise SettingError("Turn on Repo sandbox for this chat first")
                if not str(value or "").strip():
                    raise SettingError("A folder path is required")
                folders = list(harness_after["sandbox_folders"])
                if name == "sandbox_add_folder":
                    info = await asyncio.to_thread(sandbox.classify_directory, str(value))
                    if info["risk"] == "blocked":
                        raise SettingError("; ".join(info.get("reasons") or ["Folder is blocked"]))
                    if not info["exists"]:
                        raise SettingError(f"Folder {value!r} doesn't exist")
                    if info["risk"] == "warn":
                        raise SettingError("This is a risky folder. Ask the user to add it on the Sandbox page.")
                    if info["path"] not in folders:
                        folders.append(info["path"])
                        item("harness", name, "Sandbox can read", "", info["path"], True)
                else:
                    target = str(value).strip()
                    hit = next((f for f in folders if f == target or f.rstrip("/") == target.rstrip("/")), None)
                    if not hit:
                        raise SettingError(f"{value!r} isn't a sandbox folder")
                    folders.remove(hit)
                    item("harness", name, "Sandbox stops reading", "", hit, True)
                harness_after["sandbox_folders"] = folders
            else:
                raise SettingError(f"Unknown setting {raw_name!r}")
        except SettingError as exc:
            errors.append(f"{raw_name}: {exc}")
        except (TypeError, ValueError, OverflowError) as exc:
            errors.append(f"{raw_name}: invalid value ({exc})")

    before: dict[str, Any] = {}
    after: dict[str, Any] = {}
    if chat_before is not None and chat_after != chat_before:
        before["chat"], after["chat"] = chat_before, chat_after
    harness_keys = [k for k in harness_before if harness_before[k] != harness_after[k]]
    if harness_keys:
        before["harness"] = {k: harness_before[k] for k in harness_keys}
        after["harness"] = {k: harness_after[k] for k in harness_keys}
    return before, after, items, errors


def _touched(before: dict[str, Any], after: dict[str, Any]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for scope in after:
        keys = [k for k in after[scope] if (before.get(scope) or {}).get(k) != after[scope][k]]
        if keys:
            out[scope] = keys
    return out


def _overlay(
    current: dict[str, Any],
    start: dict[str, Any],
    end: dict[str, Any],
    touched: dict[str, list[str]],
) -> dict[str, Any]:
    out = copy.deepcopy(current)
    for scope, keys in touched.items():
        out.setdefault(scope, {})
        for k in keys:
            old, new, cur = (start.get(scope) or {}).get(k), end[scope][k], out[scope].get(k)
            if isinstance(new, list) and isinstance(old, list) and isinstance(cur, list):
                removed = [x for x in old if x not in new]
                added = [x for x in new if x not in old]
                out[scope][k] = [x for x in cur if x not in removed] + [x for x in added if x not in cur]
            else:
                out[scope][k] = new
    return out


def _still_matches(current: dict[str, Any], change: dict[str, Any], touched: dict[str, list[str]]) -> bool:
    for scope, keys in touched.items():
        for k in keys:
            old, new = change["before"][scope].get(k), change["after"][scope][k]
            cur = (current.get(scope) or {}).get(k)
            if isinstance(new, list) and isinstance(old, list) and isinstance(cur, list):
                if any(x not in cur for x in new if x not in old) or any(x in cur for x in old if x not in new):
                    return False
            elif cur != new:
                return False
    return True


async def _write(conv_id: str | None, target: dict[str, Any], current: dict[str, Any]) -> None:
    if "chat" in target and conv_id:
        await save_chat_snapshot(conv_id, target["chat"])
    if "harness" in target:
        await write_harness(current.get("harness") or {}, target["harness"])


async def _current(change: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if "chat" in change["after"] and change["conversation_id"]:
        conv = await db.get_conversation(change["conversation_id"])
        if not conv:
            raise SettingError("Chat was deleted")
        out["chat"] = await chat_snapshot(conv)
    if "harness" in change["after"]:
        snap = await harness_snapshot()
        out["harness"] = {k: snap[k] for k in change["after"]["harness"]}
    if "presets" in change["after"]:
        customs = await custom_presets()
        out["presets"] = {k: customs.get(k) for k in change["after"]["presets"]}
    return out


async def _write_all(change: dict[str, Any], target: dict[str, Any], current: dict[str, Any]) -> None:
    try:
        await _write(change["conversation_id"], target, current)
        if "presets" in target:
            await _write_presets(target["presets"])
    except Exception as exc:
        try:
            await _write(change["conversation_id"], current, target)
            if "presets" in current:
                await _write_presets(current["presets"])
        except Exception:
            pass
        if isinstance(exc, SettingError):
            raise
        raise SettingError(f"Couldn't save: {exc}") from exc


async def propose(
    conv_id: str | None,
    changes: dict[str, Any],
    *,
    source: str,
    reason: str = "",
    untrusted_input: bool = False,
) -> dict[str, Any]:
    conv = await db.get_conversation(conv_id) if conv_id else None
    before, after, items, errors = await plan_changes(conv, changes, source)
    if not items:
        return {"ok": not errors, "errors": errors, "change": None}
    needs_confirm = source == "model" and (untrusted_input or any(i["confirm"] for i in items))
    status = "pending" if needs_confirm else "applied"
    owner = conv_id if "chat" in after else None
    if status == "applied":
        await _write_all({"conversation_id": owner}, after, before)
    change = await db.add_setting_change(
        conversation_id=owner,
        status=status,
        source=source,
        reason=reason.strip()[:200],
        items=items,
        before=before,
        after=after,
    )
    return {"ok": True, "errors": errors, "change": change}


async def apply(change_id: str) -> dict[str, Any]:
    change = await db.get_setting_change(change_id)
    if not change:
        raise SettingError("Change not found")
    if not await db.claim_setting_change(change_id, "pending", "applying"):
        raise SettingError(f"Change is already {change['status']}")
    try:
        touched = _touched(change["before"], change["after"])
        current = await _current(change)
        target = _overlay(current, change["before"], change["after"], touched)
        await _write_all(change, target, current)
    except Exception:
        await db.update_setting_change(change_id, status="pending")
        raise
    return await db.update_setting_change(change_id, status="applied", before=current, after=target)


async def dismiss(change_id: str) -> dict[str, Any]:
    if not await db.claim_setting_change(change_id, "pending", "dismissed"):
        raise SettingError("Only a waiting change can be dismissed")
    return await db.get_setting_change(change_id)


async def undo(change_id: str) -> dict[str, Any]:
    change = await db.get_setting_change(change_id)
    if not change:
        raise SettingError("Change not found")
    if not await db.claim_setting_change(change_id, "applied", "undoing"):
        raise SettingError("Only an applied change can be undone")
    try:
        touched = _touched(change["before"], change["after"])
        current = await _current(change)
        if not _still_matches(current, change, touched):
            raise SettingError("Changed again since. Undo the later change first.")
        target = _overlay(current, change["after"], change["before"], touched)
        await _write_all(change, target, current)
    except Exception:
        await db.update_setting_change(change_id, status="applied")
        raise
    return await db.update_setting_change(change_id, status="undone")


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:32]


def _new_preset_id(name: str, taken: dict[str, Any]) -> str:
    base = f"custom-{_slug(name) or hashlib.sha1(name.encode('utf-8')).hexdigest()[:8]}"
    return next(pid for pid in (base, *(f"{base}-{n}" for n in range(2, len(taken) + 3))) if pid not in taken)


async def save_preset(
    conv_id: str | None,
    name: str,
    *,
    source: str,
    snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    name = " ".join(str(name).split())
    if not name:
        raise SettingError("Preset name is required")
    if len(name) > PRESET_NAME_MAX:
        raise SettingError(f"Preset names can have at most {PRESET_NAME_MAX} characters")
    taken = {n.lower() for p in PRESETS.values() for n in (p["name"], p["id"])}
    if name.lower() in taken:
        raise SettingError("That name is taken by a built-in preset")
    if snapshot is not None:
        snap = snapshot
    else:
        conv = await db.get_conversation(conv_id) if conv_id else None
        if not conv:
            raise SettingError("Chat not found")
        snap = await chat_snapshot(conv)
    customs = await custom_presets()
    pid = next((k for k, p in customs.items() if p["name"].lower() == name.lower()), None) or _new_preset_id(name, customs)
    preset = {
        "id": pid,
        "name": name,
        "description": "",
        "custom": True,
        **{k: snap.get(k, PRESETS["thinking"][k]) for k in PARAM_KEYS},
        "default_tools": list(snap["enabled_tools"]),
        "system_prompt": snap["system_prompt"],
    }
    old = customs.get(pid)
    status = "pending" if source == "model" else "applied"
    change = await db.add_setting_change(
        conversation_id=None,
        status=status,
        source=source,
        reason="",
        items=[{
            "scope": "harness",
            "name": "save_preset",
            "label": "Save preset",
            "old": old["name"] if old else "",
            "new": name,
            "confirm": True,
            "note": "Replaces the saved preset with the same name" if old else "",
        }],
        before={"presets": {pid: old}},
        after={"presets": {pid: preset}},
    )
    if status == "applied":
        await _write_presets({pid: preset})
    return {"ok": True, "errors": [], "change": change}


async def _write_presets(target: dict[str, Any]) -> None:
    customs = await custom_presets()
    for pid, preset in target.items():
        if preset is None:
            customs.pop(pid, None)
        else:
            customs[pid] = preset
    await db.set_app_setting("custom_presets", customs)
    default = await db.get_app_setting("default_preset", "thinking")
    if default not in PRESETS and default not in customs:
        await db.set_app_setting("default_preset", "thinking")


async def delete_preset(preset_id: str) -> dict[str, Any] | None:
    customs = await custom_presets()
    if preset_id not in customs:
        return None
    before: dict[str, Any] = {"presets": {preset_id: customs[preset_id]}}
    after: dict[str, Any] = {"presets": {preset_id: None}}
    if await db.get_app_setting("default_preset", "thinking") == preset_id:
        before["harness"], after["harness"] = {"default_preset": preset_id}, {"default_preset": "thinking"}
    await _write_presets(after["presets"])
    return await db.add_setting_change(
        conversation_id=None,
        status="applied",
        source="user",
        reason="",
        items=[{
            "scope": "harness",
            "name": "delete_preset",
            "label": "Delete preset",
            "old": customs[preset_id]["name"],
            "new": "",
            "confirm": False,
            "note": "",
        }],
        before=before,
        after=after,
    )


async def describe(conv_id: str | None) -> str:
    conv = await db.get_conversation(conv_id) if conv_id else None
    presets = await all_presets()
    chat = await chat_snapshot(conv) if conv else None
    if chat:
        chat = {
            "preset": chat["preset"],
            "thinking": chat["enable_thinking"],
            "thinking_level": chat["reasoning_effort"],
            **{n: chat[v[0]] for n, v in NUMBERS.items()},
            "tools": chat["enabled_tools"],
            "system_prompt": _fmt(chat["system_prompt"]),
        }
    recent = await db.list_setting_changes(conv_id, limit=5)
    harness = await harness_snapshot()
    hide_paths = not chat or "repo_sandbox" not in chat["tools"]
    if hide_paths:
        harness["sandbox_folders"] = f"{len(harness['sandbox_folders'])} folders (turn on Repo sandbox to see paths)"
        for c in recent:
            c["items"] = [i for i in c["items"] if not i["name"].startswith("sandbox_")]
    return json.dumps(
        {
            "chat": chat,
            "harness": harness,
            "presets": {p["id"]: preset_label(p) for p in presets.values()},
            "names": setting_names(presets),
            "recent_changes": [
                {"id": c["id"], "status": c["status"], "items": [f"{i['label']}: {i['old']} -> {i['new']}" for i in c["items"]]}
                for c in recent
            ],
        },
        ensure_ascii=False,
    )


def tool_result(result: dict[str, Any]) -> str:
    change = result.get("change")
    out: dict[str, Any] = {"settings_card": bool(change)}
    if change:
        out["change_id"] = change["id"]
        out["status"] = change["status"]
        out["items"] = [f"{i['label']}: {i['old']} -> {i['new']}" for i in change["items"]]
        if change["status"] == "pending":
            out["note"] = "Waiting for the user to press Apply on the card. Not applied yet. Don't say it's done."
        else:
            out["note"] = "Applied. Chat changes take effect from the user's next message."
    if result.get("errors"):
        out["errors"] = result["errors"]
    if not change and not result.get("errors"):
        out["note"] = "Nothing to change; the values are already set."
    return json.dumps(out, ensure_ascii=False)


def card_for_ui(change: dict[str, Any]) -> dict[str, Any]:
    return {k: change[k] for k in ("id", "status", "source", "reason", "items", "created_at", "conversation_id")}
