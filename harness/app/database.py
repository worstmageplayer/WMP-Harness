import json
import logging
import os
import re
import shutil
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import aiosqlite

from .config import DATA_DIR, DB_PATH, PRESETS, WORKSPACE_DIR

logger = logging.getLogger(__name__)


def _from_json(raw: str | None, empty: Any) -> Any:
    try:
        value = json.loads(raw or "null")
    except ValueError:
        logger.warning("Skipped damaged saved data: %.80r", raw)
        return empty
    return value if isinstance(value, type(empty)) else empty


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def make_private(path: Path, mode: int) -> None:
    try:
        path.chmod(mode)
    except OSError as exc:
        logger.warning("Couldn't make %s private: %s", path, exc)


def _copy_replace_writable(path: Path) -> None:
    """Copy a readable file to a writable sibling temp file and atomically replace it."""
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        os.close(fd)
        shutil.copyfile(path, tmp_path)
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _ensure_writable_db(db_path: Path) -> None:
    """Auto-heal a non-writable SQLite DB (e.g. root-owned from Docker) and its sidecars."""
    db_path = Path(db_path)
    if not db_path.is_file():
        return

    if not os.access(db_path.parent, os.W_OK):
        if not os.access(db_path, os.W_OK):
            logger.warning(
                "Database %s is non-writable and parent directory %s is not writable; cannot auto-heal.",
                db_path,
                db_path.parent,
            )
        return

    wal_path = db_path.with_name(f"{db_path.name}-wal")
    shm_path = db_path.with_name(f"{db_path.name}-shm")
    healed: list[str] = []
    db_healed = False

    if not os.access(db_path, os.W_OK):
        if not os.access(db_path, os.R_OK):
            logger.warning(
                "Database %s is neither writable nor readable; skipping auto-heal.",
                db_path,
            )
            return
        _copy_replace_writable(db_path)
        db_healed = True
        healed.append(db_path.name)

    if wal_path.is_file():
        wal_writable = os.access(wal_path, os.W_OK)
        wal_size = wal_path.stat().st_size
        if wal_size == 0:
            if db_healed or not wal_writable:
                wal_path.unlink(missing_ok=True)
                healed.append(f"{wal_path.name} (removed empty)")
        elif not wal_writable:
            if os.access(wal_path, os.R_OK):
                _copy_replace_writable(wal_path)
                healed.append(f"{wal_path.name} (copy-replaced)")
            else:
                logger.warning(
                    "WAL sidecar %s is non-empty and unreadable; skipping auto-heal.",
                    wal_path,
                )

    if shm_path.is_file():
        shm_writable = os.access(shm_path, os.W_OK)
        if db_healed or not shm_writable:
            shm_path.unlink(missing_ok=True)
            healed.append(f"{shm_path.name} (removed)")

    if healed:
        logger.warning(
            "Auto-healed non-writable SQLite file(s) in %s: %s",
            db_path.parent,
            ", ".join(healed),
        )


async def init_db() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    make_private(DATA_DIR, 0o700)
    WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
    _ensure_writable_db(DB_PATH)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.execute("PRAGMA foreign_keys=ON;")
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                title_state TEXT NOT NULL DEFAULT 'pending',
                preset TEXT NOT NULL DEFAULT 'thinking',
                system_prompt TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL DEFAULT '',
                thinking TEXT NOT NULL DEFAULT '',
                tool_events_json TEXT NOT NULL DEFAULT '[]',
                metrics_json TEXT NOT NULL DEFAULT '{}',
                attachments_json TEXT NOT NULL DEFAULT '[]',
                continuation_json TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
            )
            """
        )
        conv_col_cursor = await db.execute("PRAGMA table_info(conversations)")
        conv_cols = {row[1] for row in await conv_col_cursor.fetchall()}
        if "title_state" not in conv_cols:
            await db.execute(
                "ALTER TABLE conversations ADD COLUMN title_state TEXT NOT NULL DEFAULT 'pending'"
            )
            await db.execute(
                "UPDATE conversations SET title_state = 'manual' WHERE lower(trim(title)) NOT IN ('new chat', '')"
            )
        if "params_json" not in conv_cols:
            await db.execute(
                "ALTER TABLE conversations ADD COLUMN params_json TEXT NOT NULL DEFAULT ''"
            )
        col_cursor = await db.execute("PRAGMA table_info(messages)")
        msg_cols = {row[1] for row in await col_cursor.fetchall()}
        if "continuation_json" not in msg_cols:
            await db.execute(
                "ALTER TABLE messages ADD COLUMN continuation_json TEXT NOT NULL DEFAULT ''"
            )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS context_compactions (
                id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                summary_markdown TEXT NOT NULL,
                sections_json TEXT NOT NULL DEFAULT '[]',
                discarded_json TEXT NOT NULL DEFAULT '[]',
                covered_message_ids_json TEXT NOT NULL DEFAULT '[]',
                tokens_before INTEGER NOT NULL DEFAULT 0,
                tokens_after INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS setting_changes (
                id TEXT PRIMARY KEY,
                conversation_id TEXT,
                status TEXT NOT NULL,
                source TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                items_json TEXT NOT NULL DEFAULT '[]',
                before_json TEXT NOT NULL DEFAULT '{}',
                after_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        for unfinished, before in (("applying", "pending"), ("undoing", "applied")):
            await db.execute("UPDATE setting_changes SET status = ? WHERE status = ?", (before, unfinished))
        await db.commit()


def _valid_preset_id(preset: str | None) -> bool:
    return bool(preset) and (preset in PRESETS or str(preset).startswith("custom-"))


async def get_app_setting(key: str, default: Any = None) -> Any:
    try:
        async with aiosqlite.connect(DB_PATH) as db:
            cursor = await db.execute("SELECT value_json FROM app_settings WHERE key = ?", (key,))
            row = await cursor.fetchone()
    except aiosqlite.OperationalError:
        return default
    if not row:
        return default
    try:
        return json.loads(row[0])
    except json.JSONDecodeError:
        return default


async def set_app_setting(key: str, value: Any) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO app_settings (key, value_json, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at
            """,
            (key, json.dumps(value), _now_iso()),
        )
        await db.commit()


def _row_to_change(row: aiosqlite.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "conversation_id": row["conversation_id"],
        "status": row["status"],
        "source": row["source"],
        "reason": row["reason"],
        "items": _from_json(row["items_json"], []),
        "before": _from_json(row["before_json"], {}),
        "after": _from_json(row["after_json"], {}),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


async def add_setting_change(
    *,
    conversation_id: str | None,
    status: str,
    source: str,
    reason: str,
    items: list[dict[str, Any]],
    before: dict[str, Any],
    after: dict[str, Any],
) -> dict[str, Any]:
    change_id = uuid.uuid4().hex[:12]
    now = _now_iso()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO setting_changes
            (id, conversation_id, status, source, reason, items_json, before_json, after_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                change_id,
                conversation_id,
                status,
                source,
                reason,
                json.dumps(items),
                json.dumps(before),
                json.dumps(after),
                now,
                now,
            ),
        )
        await db.commit()
    return await get_setting_change(change_id)


async def get_setting_change(change_id: str) -> dict[str, Any] | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT * FROM setting_changes WHERE id = ?", (change_id,))
        row = await cursor.fetchone()
    return _row_to_change(row) if row else None


async def update_setting_change(change_id: str, **fields: Any) -> dict[str, Any] | None:
    cols: list[str] = []
    values: list[Any] = []
    for key in ("status", "items", "before", "after"):
        if key in fields:
            cols.append(f"{key}_json = ?" if key != "status" else "status = ?")
            values.append(fields[key] if key == "status" else json.dumps(fields[key]))
    cols.append("updated_at = ?")
    values.append(_now_iso())
    values.append(change_id)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(f"UPDATE setting_changes SET {', '.join(cols)} WHERE id = ?", values)
        await db.commit()
    return await get_setting_change(change_id)


async def claim_setting_change(change_id: str, from_status: str, to_status: str) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "UPDATE setting_changes SET status = ?, updated_at = ? WHERE id = ? AND status = ?",
            (to_status, _now_iso(), change_id, from_status),
        )
        await db.commit()
        return cursor.rowcount > 0


async def list_setting_changes(conversation_id: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        if conversation_id:
            cursor = await db.execute(
                """
                SELECT * FROM setting_changes
                WHERE conversation_id = ? OR conversation_id IS NULL
                ORDER BY created_at DESC LIMIT ?
                """,
                (conversation_id, limit),
            )
        else:
            cursor = await db.execute(
                "SELECT * FROM setting_changes WHERE conversation_id IS NULL ORDER BY created_at DESC LIMIT ?",
                (limit,),
            )
        rows = await cursor.fetchall()
    return [_row_to_change(r) for r in rows]


async def list_conversations() -> list[dict[str, Any]]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            """
            SELECT c.id, c.title, c.title_state, c.preset, c.system_prompt, c.created_at, c.updated_at,
                   COUNT(m.id) AS message_count
            FROM conversations c
            LEFT JOIN messages m ON m.conversation_id = c.id
            GROUP BY c.id
            ORDER BY c.updated_at DESC
            """
        )
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]


PLACEHOLDER_TITLES = {"", "new chat", "untitled chat"}


def is_placeholder_title(title: str | None) -> bool:
    return (title or "").strip().lower() in PLACEHOLDER_TITLES


async def create_conversation(
    title: str = "New Chat",
    preset: str = "thinking",
    system_prompt: str | None = None,
) -> dict[str, Any]:
    conv_id = uuid.uuid4().hex[:12]
    title_state = "pending" if is_placeholder_title(title) else "manual"
    now = _now_iso()
    preset_id = preset if _valid_preset_id(preset) else "thinking"
    preset_cfg = PRESETS.get(preset_id, PRESETS["thinking"])
    prompt = preset_cfg["system_prompt"] if system_prompt is None else system_prompt

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO conversations (id, title, title_state, preset, system_prompt, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (conv_id, title, title_state, preset_id, prompt, now, now),
        )
        await db.commit()

    return {
        "id": conv_id,
        "title": title,
        "title_state": title_state,
        "preset": preset_id,
        "system_prompt": prompt,
        "created_at": now,
        "updated_at": now,
        "message_count": 0,
    }


def _row_to_compaction(row: aiosqlite.Row | None) -> dict[str, Any] | None:
    if not row:
        return None
    return {
        "id": row["id"],
        "conversation_id": row["conversation_id"],
        "active": bool(row["active"]),
        "summary_markdown": row["summary_markdown"] or "",
        "sections": _from_json(row["sections_json"], []),
        "discarded": _from_json(row["discarded_json"], []),
        "covered_message_ids": _from_json(row["covered_message_ids_json"], []),
        "tokens_before": int(row["tokens_before"] or 0),
        "tokens_after": int(row["tokens_after"] or 0),
        "created_at": row["created_at"],
    }


async def _fetch_active_compaction(db: aiosqlite.Connection, conv_id: str) -> dict[str, Any] | None:
    cursor = await db.execute(
        """
        SELECT * FROM context_compactions
        WHERE conversation_id = ? AND active = 1
        ORDER BY created_at DESC, rowid DESC
        LIMIT 1
        """,
        (conv_id,),
    )
    row = await cursor.fetchone()
    return _row_to_compaction(row)


async def save_compaction(
    conv_id: str,
    *,
    summary_markdown: str,
    sections: list[dict[str, Any]],
    discarded: list[dict[str, Any]],
    covered_message_ids: list[str],
    tokens_before: int = 0,
    tokens_after: int = 0,
) -> dict[str, Any]:
    comp_id = uuid.uuid4().hex[:12]
    now = _now_iso()

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("PRAGMA foreign_keys=ON;")

        # Union covered_message_ids with any currently active compaction(s) so chained compactions stay non-destructive
        active_cursor = await db.execute(
            """
            SELECT covered_message_ids_json FROM context_compactions
            WHERE conversation_id = ? AND active = 1
            ORDER BY created_at ASC, rowid ASC
            """,
            (conv_id,),
        )
        active_rows = await active_cursor.fetchall()
        merged_ids: list[str] = []
        seen_ids: set[str] = set()
        for row in active_rows:
            for mid in _from_json(row["covered_message_ids_json"], []):
                mid_str = str(mid)
                if mid_str and mid_str not in seen_ids:
                    seen_ids.add(mid_str)
                    merged_ids.append(mid_str)
        for mid in covered_message_ids or []:
            mid_str = str(mid)
            if mid_str and mid_str not in seen_ids:
                seen_ids.add(mid_str)
                merged_ids.append(mid_str)

        await db.execute(
            "UPDATE context_compactions SET active = 0 WHERE conversation_id = ? AND active = 1",
            (conv_id,),
        )
        await db.execute(
            """
            INSERT INTO context_compactions (
                id, conversation_id, active, summary_markdown,
                sections_json, discarded_json, covered_message_ids_json,
                tokens_before, tokens_after, created_at
            ) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                comp_id,
                conv_id,
                summary_markdown,
                json.dumps(sections),
                json.dumps(discarded),
                json.dumps(merged_ids),
                int(tokens_before),
                int(tokens_after),
                now,
            ),
        )
        await db.execute(
            "UPDATE conversations SET updated_at = ? WHERE id = ?",
            (now, conv_id),
        )
        await db.commit()

    return {
        "id": comp_id,
        "conversation_id": conv_id,
        "active": True,
        "summary_markdown": summary_markdown,
        "sections": sections,
        "discarded": discarded,
        "covered_message_ids": merged_ids,
        "tokens_before": int(tokens_before),
        "tokens_after": int(tokens_after),
        "created_at": now,
    }


async def undo_active_compaction(conv_id: str) -> dict[str, Any] | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("PRAGMA foreign_keys=ON;")
        existing = await _fetch_active_compaction(db, conv_id)
        if not existing:
            return None

        await db.execute(
            "DELETE FROM context_compactions WHERE conversation_id = ? AND active = 1",
            (conv_id,),
        )
        prev_cursor = await db.execute(
            """
            SELECT id FROM context_compactions
            WHERE conversation_id = ?
            ORDER BY created_at DESC, rowid DESC
            LIMIT 1
            """,
            (conv_id,),
        )
        prev_row = await prev_cursor.fetchone()
        if prev_row:
            await db.execute(
                "UPDATE context_compactions SET active = 1 WHERE id = ?",
                (prev_row["id"],),
            )
        await db.execute(
            "UPDATE conversations SET updated_at = ? WHERE id = ?",
            (_now_iso(), conv_id),
        )
        await db.commit()
        return await _fetch_active_compaction(db, conv_id)


async def get_conversation(conv_id: str) -> dict[str, Any] | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT * FROM conversations WHERE id = ?",
            (conv_id,),
        )
        row = await cursor.fetchone()
        if not row:
            return None
        conv = dict(row)
        conv["params"] = _from_json(conv.pop("params_json", ""), {}) or None

        msg_cursor = await db.execute(
            """
            SELECT * FROM messages
            WHERE conversation_id = ?
            ORDER BY created_at ASC, rowid ASC
            """,
            (conv_id,),
        )
        msg_rows = await msg_cursor.fetchall()
        messages = []
        for m in msg_rows:
            cont = _from_json(m["continuation_json"], {})
            messages.append(
                {
                    "id": m["id"],
                    "conversation_id": m["conversation_id"],
                    "role": m["role"],
                    "content": m["content"],
                    "thinking": m["thinking"],
                    "tool_events": _from_json(m["tool_events_json"], []),
                    "metrics": _from_json(m["metrics_json"], {}),
                    "attachments": _from_json(m["attachments_json"], []),
                    "truncated": bool(cont),
                    "stop_reason": (cont.get("reason") or "length") if cont else None,
                    "created_at": m["created_at"],
                }
            )
        conv["messages"] = messages
        conv["active_compaction"] = await _fetch_active_compaction(db, conv_id)
        return conv


async def set_auto_title(conv_id: str, title: str) -> bool:
    """Save a model-generated title unless the user named the chat in the meantime."""
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            """
            UPDATE conversations SET title = ?, title_state = 'auto'
            WHERE id = ? AND title_state = 'pending'
            """,
            (title, conv_id),
        )
        await db.commit()
        return cursor.rowcount > 0


async def update_conversation(
    conv_id: str,
    *,
    title: str | None = None,
    title_state: str | None = None,
    preset: str | None = None,
    system_prompt: str | None = None,
    params: dict[str, Any] | None = None,
    touch: bool = True,
) -> dict[str, Any] | None:
    fields: list[str] = []
    values: list[Any] = []
    if title is not None:
        fields.append("title = ?")
        values.append(title.strip() or "Untitled Chat")
    if title_state is not None:
        fields.append("title_state = ?")
        values.append(title_state)
    if preset is not None and _valid_preset_id(preset):
        fields.append("preset = ?")
        values.append(preset)
    if system_prompt is not None:
        fields.append("system_prompt = ?")
        values.append(system_prompt)
    if params is not None:
        fields.append("params_json = ?")
        values.append(json.dumps(params))
    if not fields:
        return await get_conversation(conv_id)

    if touch:
        fields.append("updated_at = ?")
        values.append(_now_iso())
    values.append(conv_id)

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            f"UPDATE conversations SET {', '.join(fields)} WHERE id = ?",
            values,
        )
        await db.commit()
    return await get_conversation(conv_id)


_CONVERSATION_TABLES = (
    ("conversations", "id"),
    ("messages", "conversation_id"),
    ("context_compactions", "conversation_id"),
    ("setting_changes", "conversation_id"),
)


async def delete_conversation(conv_id: str) -> dict[str, list[dict[str, Any]]] | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("PRAGMA foreign_keys=ON;")
        await db.execute("BEGIN IMMEDIATE")
        rows: dict[str, list[dict[str, Any]]] = {}
        for table, key in _CONVERSATION_TABLES:
            cursor = await db.execute(f"SELECT * FROM {table} WHERE {key} = ? ORDER BY rowid", (conv_id,))
            rows[table] = [dict(r) for r in await cursor.fetchall()]
        if not rows["conversations"]:
            return None
        await db.execute("DELETE FROM conversations WHERE id = ?", (conv_id,))
        await db.execute("DELETE FROM setting_changes WHERE conversation_id = ?", (conv_id,))
        await db.commit()
        return rows


async def restore_conversation(rows: dict[str, list[dict[str, Any]]]) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        for table, _ in _CONVERSATION_TABLES:
            for row in rows[table]:
                columns, marks = ", ".join(row), ", ".join("?" * len(row))
                await db.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})", tuple(row.values()))
        await db.commit()


async def add_message(
    conversation_id: str,
    role: str,
    content: str,
    *,
    thinking: str = "",
    tool_events: list[dict[str, Any]] | None = None,
    metrics: dict[str, Any] | None = None,
    attachments: list[dict[str, Any]] | None = None,
    continuation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    msg_id = uuid.uuid4().hex[:12]
    now = _now_iso()
    tool_events = tool_events or []
    metrics = metrics or {}
    attachments = attachments or []

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO messages (
                id, conversation_id, role, content, thinking,
                tool_events_json, metrics_json, attachments_json, continuation_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                msg_id,
                conversation_id,
                role,
                content,
                thinking,
                json.dumps(tool_events),
                json.dumps(metrics),
                json.dumps(attachments),
                json.dumps(continuation) if continuation else "",
                now,
            ),
        )
        await db.execute(
            "UPDATE conversations SET updated_at = ? WHERE id = ?",
            (now, conversation_id),
        )
        await db.commit()

    return {
        "id": msg_id,
        "conversation_id": conversation_id,
        "role": role,
        "content": content,
        "thinking": thinking,
        "tool_events": tool_events,
        "metrics": metrics,
        "attachments": attachments,
        "truncated": bool(continuation),
        "stop_reason": (continuation.get("reason") or "length") if continuation else None,
        "created_at": now,
    }


async def get_message_continuation(conversation_id: str, msg_id: str) -> dict[str, Any] | None:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "SELECT continuation_json FROM messages WHERE id = ? AND conversation_id = ?",
            (msg_id, conversation_id),
        )
        row = await cursor.fetchone()
    return _from_json(row[0], {}) or None if row else None


async def update_message(
    conversation_id: str,
    msg_id: str,
    *,
    content: str,
    thinking: str,
    tool_events: list[dict[str, Any]],
    metrics: dict[str, Any],
    continuation: dict[str, Any] | None,
) -> None:
    now = _now_iso()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            UPDATE messages SET content = ?, thinking = ?, tool_events_json = ?,
                metrics_json = ?, continuation_json = ?
            WHERE id = ? AND conversation_id = ?
            """,
            (
                content,
                thinking,
                json.dumps(tool_events),
                json.dumps(metrics),
                json.dumps(continuation) if continuation else "",
                msg_id,
                conversation_id,
            ),
        )
        await db.execute(
            "UPDATE conversations SET updated_at = ? WHERE id = ?",
            (now, conversation_id),
        )
        await db.commit()


def _quoted(text: str) -> list[str]:
    return [f"> {line}".rstrip() for line in text.splitlines()]


def _exported_tool(event: dict[str, Any]) -> list[str]:
    lines = [f"> **Tool `{event.get('name', 'tool')}`**", f"> Args: `{json.dumps(event.get('arguments', {}))}`"]
    result = str(event.get("result") or "").strip()
    if result:
        fence = "`" * max(3, *(len(run) + 1 for run in re.findall(r"`+", result) or [""]))
        lines += [">", f"> {fence}", *_quoted(result), f"> {fence}"]
    return [*lines, ""]


def export_markdown(conv: dict[str, Any], assistant_label: str = "Assistant") -> str:
    lines = [
        f"# {conv['title']}",
        "",
        f"- **Preset:** `{conv['preset']}`",
        f"- **Created:** `{conv['created_at']}`",
        "",
        "---",
        "",
    ]
    for msg in conv.get("messages", []):
        lines += [f"## {'User' if msg['role'] == 'user' else assistant_label}", ""]
        if msg.get("thinking"):
            lines += ["<details><summary>Thinking</summary>", "", msg["thinking"], "", "</details>", ""]
        for event in msg.get("tool_events") or []:
            lines += _exported_tool(event)
        names = [str(a.get("name") or "file") for a in msg.get("attachments") or []]
        if names:
            lines += [f"Attached: {', '.join(names)}", ""]
        lines += [msg.get("content", ""), ""]
    return "\n".join(lines)
