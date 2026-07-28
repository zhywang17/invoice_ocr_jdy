"""任务存储：SQLite 任务表，支撑幂等去重、失败重试计数、崩溃恢复。"""

from __future__ import annotations

import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path

TASK_PENDING = "pending"
TASK_PROCESSING = "processing"
TASK_DONE = "done"
TASK_FAILED = "failed"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  data_id TEXT NOT NULL,
  file_key TEXT NOT NULL,
  file_name TEXT DEFAULT '',
  file_url TEXT DEFAULT '',
  file_count INTEGER DEFAULT 1,
  status TEXT NOT NULL DEFAULT 'pending',
  attempts INTEGER NOT NULL DEFAULT 0,
  engine TEXT DEFAULT '',
  error TEXT DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(data_id, file_key)
);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat()


class TaskStore:
    def __init__(self, db_path: str | Path):
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock, self._conn:
            self._conn.executescript(_SCHEMA)

    def create(
        self,
        data_id: str,
        file_key: str,
        file_name: str,
        file_url: str,
        file_count: int = 1,
    ) -> bool:
        """幂等创建任务；同 (data_id, file_key) 已存在返回 False。"""
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO tasks(data_id,file_key,file_name,file_url,file_count,status,created_at,updated_at)"
                " VALUES(?,?,?,?,?,'pending',?,?)",
                (data_id, file_key, file_name, file_url, file_count, _now(), _now()),
            )
            return cur.rowcount > 0

    def _update(self, data_id: str, file_key: str, **fields) -> None:
        fields["updated_at"] = _now()
        sets = ",".join(f"{k}=?" for k in fields)
        with self._lock, self._conn:
            self._conn.execute(
                f"UPDATE tasks SET {sets} WHERE data_id=? AND file_key=?",
                (*fields.values(), data_id, file_key),
            )

    def mark_processing(self, data_id: str, file_key: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE tasks SET status='processing', attempts=attempts+1, updated_at=?"
                " WHERE data_id=? AND file_key=?",
                (_now(), data_id, file_key),
            )

    def mark_done(self, data_id: str, file_key: str, engine: str = "") -> None:
        self._update(data_id, file_key, status=TASK_DONE, engine=engine, error="")

    def note_retry(self, data_id: str, file_key: str, error: str) -> None:
        self._update(data_id, file_key, status=TASK_PENDING, error=error)

    def mark_failed(self, data_id: str, file_key: str, error: str) -> None:
        self._update(data_id, file_key, status=TASK_FAILED, error=error)

    def reset(self, data_id: str) -> None:
        """管理端手动重推：状态与计数归零。"""
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE tasks SET status='pending', attempts=0, error='', updated_at=? WHERE data_id=?",
                (_now(), data_id),
            )

    def attempts(self, data_id: str, file_key: str) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT attempts FROM tasks WHERE data_id=? AND file_key=?",
                (data_id, file_key),
            ).fetchone()
        return int(row["attempts"]) if row else 0

    def get(self, data_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM tasks WHERE data_id=? ORDER BY id DESC LIMIT 1",
                (data_id,),
            ).fetchone()
        return dict(row) if row else None

    def unfinished(self) -> list[dict]:
        """崩溃恢复：pending 及 processing（处理中崩溃）的任务。"""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM tasks WHERE status IN ('pending','processing') ORDER BY id"
            ).fetchall()
        return [dict(r) for r in rows]

    def list(self, status: str | None = None, limit: int = 100) -> list[dict]:
        sql = "SELECT * FROM tasks"
        args: tuple = ()
        if status:
            sql += " WHERE status=?"
            args = (status,)
        sql += " ORDER BY id DESC LIMIT ?"
        args = (*args, limit)
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, args).fetchall()]
