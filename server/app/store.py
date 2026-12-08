r"""任务存储：SQLite 单文件，够用且无需额外服务。

任务状态机：
    uploading -> uploaded -> transcribing -> structuring -> done
                                     \-> failed
"""

import json
import sqlite3
import threading
import time
import uuid
from typing import Any

from .config import DB_PATH

_lock = threading.Lock()


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _lock, _conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                id          TEXT PRIMARY KEY,
                title       TEXT NOT NULL,
                status      TEXT NOT NULL,
                progress    INTEGER NOT NULL DEFAULT 0,
                created_at  REAL NOT NULL,
                video_path  TEXT,
                duration    REAL,
                transcript  TEXT,
                report      TEXT,
                error       TEXT
            )
            """
        )


def create_task(title: str) -> dict[str, Any]:
    task_id = uuid.uuid4().hex[:12]
    with _lock, _conn() as conn:
        conn.execute(
            "INSERT INTO tasks (id, title, status, progress, created_at) "
            "VALUES (?, ?, 'uploading', 0, ?)",
            (task_id, title, time.time()),
        )
    return get_task(task_id)  # type: ignore[return-value]


def get_task(task_id: str) -> dict[str, Any] | None:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if row is None:
        return None
    return _row_to_dict(row)


def list_tasks(limit: int = 50) -> list[dict[str, Any]]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


def update_task(task_id: str, **fields: Any) -> None:
    """更新字段；transcript/report 传 Python 对象，自动序列化为 JSON。"""
    allowed = {"status", "progress", "video_path", "duration", "transcript", "report", "error", "title"}
    unknown = set(fields) - allowed
    if unknown:
        raise ValueError(f"不可更新的字段: {unknown}")

    payload: dict[str, Any] = {}
    for key, value in fields.items():
        if key in ("transcript", "report") and value is not None:
            payload[key] = json.dumps(value, ensure_ascii=False)
        else:
            payload[key] = value

    if not payload:
        return
    assignments = ", ".join(f"{k} = ?" for k in payload)
    with _lock, _conn() as conn:
        conn.execute(
            f"UPDATE tasks SET {assignments} WHERE id = ?",
            (*payload.values(), task_id),
        )


def delete_task(task_id: str) -> None:
    with _lock, _conn() as conn:
        conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    for key in ("transcript", "report"):
        if data.get(key):
            data[key] = json.loads(data[key])
    return data
