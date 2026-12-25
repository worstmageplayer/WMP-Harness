import asyncio
import copy
import hashlib
import json
import logging
import re
from typing import Any

from . import database as db
from . import sandbox
from .config import PRESETS, THINKING_LEVELS, TOOL_GROUPS
from .docker_control import read_env_settings, write_env_settings

logger = logging.getLogger(__name__)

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


def _idle_label(minutes: int) -> str:
    return "Never" if minutes == 0 else f"{minutes} min"


class _Plan:
    def __init__(self, presets: dict[str, Any], chat: dict[str, Any] | None, harness: dict[str, Any], source: str) -> None:
        self.presets = presets
        self.source = source
        self.chat_before = chat
        self.harness_before = harness
        self.chat = copy.deepcopy(chat)
        self.harness = copy.deepcopy(harness)
        self.items: list[dict[str, Any]] = []

    async def set(self, name: str, value: Any) -> None:
        if name in ("preset", "thinking", "thinking_level", "system_prompt") or name in NUMBERS or name.startswith("tools."):
            if self.chat is None:
                raise SettingError("Chat settings need an open chat")
            self._set_chat(name, value)
        elif name == "default_preset":
            self._set_default_preset(value)
        elif name == "auto_titles":
            self._replace("harness", name, name, "Auto chat titles", _bool(value), True)
        elif name == "idle_stop_minutes":
            self._set_idle_stop(value)
        elif name in ("sandbox_add_folder", "sandbox_remove_folder"):
            await self._set_folder(name, value)
        else:
            raise SettingError(f"Unknown setting {name!r}")

    def _item(self, scope: str, name: str, label: str, old: Any, new: Any, confirm: bool, text: str = "") -> None:
        if old != new:
            fields = {"scope": scope, "name": name, "label": label, "old": _fmt(old), "new": _fmt(new)}
            self.items.append({**fields, "confirm": confirm, "note": "", "text": text})

    def _replace(self, scope: str, name: str, key: str, label: str, new: Any, confirm: bool, text: str = "") -> None:
        values = self.chat if scope == "chat" else self.harness
        self._item(scope, name, label, values[key], new, confirm, text)
        values[key] = new

    def _find_preset(self, value: Any) -> dict[str, Any]:
        match = find_preset(self.presets, value)
        if not match:
            raise SettingError(f"Unknown preset {value!r}")
        return match

    def _set_chat(self, name: str, value: Any) -> None:
        if name == "preset":
            self._set_preset(value)
        elif name == "thinking":
            self._replace("chat", name, "enable_thinking", "Thinking", _bool(value), False)
        elif name == "thinking_level":
            level = str(value).strip().lower()
            if level not in THINKING_LEVELS:
                raise SettingError(f"Thinking level must be one of: {', '.join(THINKING_LEVELS)}")
            self._replace("chat", name, "reasoning_effort", "Thinking level", level, False)
        elif name == "system_prompt":
            prompt = str(value).strip()
            if not prompt:
                raise SettingError("System prompt can't be empty")
            self._replace("chat", name, name, "System prompt", prompt, True, text=prompt)
        elif name in NUMBERS:
            self._replace("chat", name, NUMBERS[name][0], NUMBERS[name][1], _number(name, value), False)
        else:
            self._set_tool_group(name, value)

    def _set_preset(self, value: Any) -> None:
        match = self._find_preset(value)
        before = copy.deepcopy(self.chat)
        old_preset = self.presets.get(before["preset"], {})
        self.chat.update(preset_params(match))
        if before["system_prompt"].strip() == str(old_preset.get("system_prompt", "")).strip():
            self.chat["system_prompt"] = match["system_prompt"]
        old_label = preset_label(old_preset) or before["preset"]
        if old_preset.get("id") == match["id"] and before != self.chat:
            old_label = f"{old_label} (modified)"
        self._item("chat", "preset", "Preset", old_label, preset_label(match), True)

    def _set_tool_group(self, name: str, value: Any) -> None:
        group = name.split(".", 1)[1]
        if group not in TOOL_GROUP_NAMES:
            raise SettingError(f"Unknown tool group {group!r}")
        on = _bool(value)
        others = [g for g in self.chat["enabled_tools"] if g != group]
        was = group in self.chat["enabled_tools"]
        self._item("chat", name, TOOL_GROUP_NAMES[group], was, on, on)
        if on != was:
            self.chat["enabled_tools"] = [*others, group] if on else others

    def _set_default_preset(self, value: Any) -> None:
        match = self._find_preset(value)
        old = self.harness["default_preset"]
        self._item("harness", "default_preset", "Preset for new chats", preset_label(self.presets.get(old, {})) or old, preset_label(match), True)
        self.harness["default_preset"] = match["id"]

    def _set_idle_stop(self, value: Any) -> None:
        try:
            minutes = int(float(value))
        except (TypeError, ValueError, OverflowError):
            minutes = None
        if minutes not in IDLE_STOP_CHOICES:
            raise SettingError("Idle stop must be 0, 15, 30 or 60 minutes")
        old = self.harness["idle_stop_minutes"]
        self._item("harness", "idle_stop_minutes", "Stop when idle", _idle_label(old), _idle_label(minutes), True)
        self.harness["idle_stop_minutes"] = minutes

    async def _set_folder(self, name: str, value: Any) -> None:
        if self.source == "model" and (self.chat_before is None or "repo_sandbox" not in self.chat_before["enabled_tools"]):
            raise SettingError("Turn on Repo sandbox for this chat first")
        folder = str(value or "").strip()
        if not folder:
            raise SettingError("A folder path is required")
        folders = self.harness["sandbox_folders"]
        if name == "sandbox_remove_folder":
            hit = next((f for f in folders if f.rstrip("/") == folder.rstrip("/")), None)
            if not hit:
                raise SettingError(f"{value!r} isn't a sandbox folder")
            self.harness["sandbox_folders"] = [f for f in folders if f != hit]
            self._item("harness", name, "Sandbox stops reading", "", hit, True)
            return
        info = await asyncio.to_thread(sandbox.classify_directory, folder)
        if info["risk"] == "blocked":
            raise SettingError("; ".join(info.get("reasons") or ["Folder is blocked"]))
        if not info["exists"]:
            raise SettingError(f"Folder {value!r} doesn't exist")
        if info["risk"] == "warn":
            raise SettingError("This is a risky folder. Ask the user to add it on the Sandbox page.")
        if info["path"] not in folders:
            self.harness["sandbox_folders"] = [*folders, info["path"]]
            self._item("harness", name, "Sandbox can read", "", info["path"], True)

    def before_and_after(self) -> tuple[dict[str, Any], dict[str, Any]]:
        before: dict[str, Any] = {}
        after: dict[str, Any] = {}
        if self.chat != self.chat_before:
            before["chat"], after["chat"] = self.chat_before, self.chat
        changed = [k for k, old in self.harness_before.items() if old != self.harness[k]]
        if changed:
            before["harness"] = {k: self.harness_before[k] for k in changed}
            after["harness"] = {k: self.harness[k] for k in changed}
        return before, after


async def plan_changes(
    conv: dict[str, Any] | None,
    changes: dict[str, Any],
    source: str = "user",
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]], list[str]]:
    plan = _Plan(await all_presets(), await chat_snapshot(conv) if conv else None, await harness_snapshot(), source)
    errors: list[str] = []
    for raw_name, value in sorted(changes.items(), key=lambda kv: _norm(kv[0]) != "preset"):
        try:
            await plan.set(_norm(raw_name), value)
        except SettingError as exc:
            errors.append(f"{raw_name}: {exc}")
        except (TypeError, ValueError, OverflowError) as exc:
            errors.append(f"{raw_name}: invalid value ({exc})")
    before, after = plan.before_and_after()
    return before, after, plan.items, errors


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
            logger.exception("Couldn't put the old settings back")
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
