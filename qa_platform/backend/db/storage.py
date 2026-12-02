import json
import logging
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from flask import g

from ..config import DB_PATH

logger = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_db() -> sqlite3.Connection:
    """获取当前请求上下文的数据库连接（复用连接，避免频繁创建）。"""
    conn = g.get("_db_conn")
    if conn is None:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(DB_PATH), timeout=20.0)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.row_factory = sqlite3.Row
        g._db_conn = conn
    return conn


def close_db(_exception: Exception | None = None) -> None:
    """请求结束时关闭数据库连接。"""
    conn = g.pop("_db_conn", None)
    if conn is not None:
        conn.close()


def _open_conn() -> sqlite3.Connection:
    """创建独立数据库连接（供后台线程等无 Flask 请求上下文的场景使用）。"""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=20.0)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """初始化数据库表结构（启动时调用，不依赖请求上下文）。"""
    schema_file = Path(__file__).parent / "schema.sql"
    if not schema_file.exists():
        return

    sql_script = schema_file.read_text(encoding="utf-8")
    conn = sqlite3.connect(str(DB_PATH), timeout=20.0)
    try:
        with conn:
            conn.executescript(sql_script)
        # 旧库迁移：补齐新增列
        _ensure_column(conn, "cases", "description", "TEXT")
        _ensure_column(conn, "tasks", "env", "TEXT DEFAULT 'default'")
    finally:
        conn.close()


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, col_type: str) -> None:
    """检查表是否存在指定列，不存在则 ALTER TABLE 补充（兼容旧库）。"""
    cols = [row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()]
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_type}")
        conn.commit()


def recover_orphaned_tasks() -> None:
    """重启服务时，将上次意外中断残留的 RUNNING 任务标记为 INTERRUPTED。"""
    conn = sqlite3.connect(str(DB_PATH), timeout=20.0)
    try:
        with conn:
            conn.execute(
                "UPDATE tasks SET status = 'INTERRUPTED', finished_at = ? "
                "WHERE status IN ('RUNNING', 'PENDING')",
                (_now(),),
            )
    finally:
        conn.close()


# ── Cases ──────────────────────────────────────────────────────

def save_cases_batch(cases_list: list[dict[str, Any]]) -> None:
    """批量同步更新测试用例库。"""
    db = get_db()
    now = _now()
    with db:
        for c in cases_list:
            db.execute(
                """INSERT INTO cases (nodeid, module, file_path, func_name, title, description, markers, source_type, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(nodeid) DO UPDATE SET
                       module=excluded.module,
                       file_path=excluded.file_path,
                       func_name=excluded.func_name,
                       title=excluded.title,
                       description=excluded.description,
                       markers=excluded.markers,
                       updated_at=excluded.updated_at""",
                (
                    c["nodeid"],
                    c.get("module", "default"),
                    c.get("file_path", ""),
                    c.get("func_name", ""),
                    c.get("title", ""),
                    c.get("description", ""),
                    c.get("markers", ""),
                    c.get("source_type", 1),
                    now,
                ),
            )


# ── Case Results ───────────────────────────────────────────────

def save_case_results(
        task_id: str,
        case_results: list[dict[str, Any]],
        finished_at: str | None = None,
) -> None:
    """保存任务内逐用例执行结果，按 finished_at 新旧覆盖，保留各用例最近一次记录。

    后台任务线程无 Flask 请求上下文，需独立连接；并发任务场景下
    旧任务后结束时不得冲掉新任务已写入的记录。
    finished_at 缺省取当前时间；历史报表回填时传 XML 文件的 mtime。
    """
    if not case_results:
        return
    conn = _open_conn()
    ts = finished_at or _now()
    try:
        with conn:
            for r in case_results:
                conn.execute(
                    """INSERT INTO case_results (nodeid, status, task_id, finished_at)
                       VALUES (?, ?, ?, ?)
                       ON CONFLICT(nodeid) DO UPDATE SET
                           status=excluded.status,
                           task_id=excluded.task_id,
                           finished_at=excluded.finished_at
                       WHERE excluded.finished_at >= case_results.finished_at""",
                    (r["nodeid"], r["status"], task_id, ts),
                )
    finally:
        conn.close()


def has_case_results() -> bool:
    """判断逐用例执行结果表是否已有数据（启动回填判空用）。"""
    conn = _open_conn()
    try:
        return conn.execute("SELECT 1 FROM case_results LIMIT 1").fetchone() is not None
    finally:
        conn.close()


def get_last_case_results() -> dict[str, dict[str, Any]]:
    """读取全部用例最近一次执行结果，key 为 nodeid。"""
    db = get_db()
    rows = db.execute(
        "SELECT nodeid, status, task_id, finished_at FROM case_results"
    ).fetchall()
    return {row["nodeid"]: dict(row) for row in rows}


# ── Tasks ──────────────────────────────────────────────────────

def create_task(
    task_id: str,
    exec_type: str,
    targets: list[str],
    log_file: str,
    report_dir: str,
    env: str = "vs2",
) -> None:
    db = get_db()
    with db:
        db.execute(
            """INSERT INTO tasks (task_id, exec_type, env, status, targets, log_file, report_dir, created_at)
               VALUES (?, ?, ?, 'PENDING', ?, ?, ?, ?)""",
            (
                task_id,
                exec_type,
                env,
                json.dumps(targets, ensure_ascii=False),
                log_file,
                report_dir,
                _now(),
            ),
        )


def update_task_status(task_id: str, status: str) -> None:
    # 后台任务线程无 Flask 请求上下文，不能用 get_db()，需独立连接
    conn = _open_conn()
    try:
        with conn:
            conn.execute("UPDATE tasks SET status = ? WHERE task_id = ?", (status, task_id))
    finally:
        conn.close()


def finish_task(
    task_id: str,
    status: str,
    total: int,
    passed: int,
    failed: int,
    skipped: int,
    duration: float,
) -> None:
    # 后台任务线程无 Flask 请求上下文，不能用 get_db()，需独立连接
    conn = _open_conn()
    now = _now()
    try:
        with conn:
            conn.execute(
                """UPDATE tasks SET status=?, total_count=?, passed_count=?,
                   failed_count=?, skipped_count=?, duration=?, finished_at=?
                   WHERE task_id=?""",
                (status, total, passed, failed, skipped, duration, now, task_id),
            )
    finally:
        conn.close()


def get_task_by_id(task_id: str) -> dict[str, Any] | None:
    db = get_db()
    row = db.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
    return dict(row) if row else None


def get_recent_tasks(limit: int = 20) -> list[dict[str, Any]]:
    db = get_db()
    rows = db.execute(
        "SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,)
    ).fetchall()
    return [dict(r) for r in rows]

