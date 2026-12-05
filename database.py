"""
SQLite storage layer. Two tables:
  sessions  - one row per unified work session
  findings  - one row per candidate finding produced by local/cloud reasoning

Every finding is written here regardless of whether it was important
enough to pop up a notification (report requirement: "no information
is permanently lost").
"""
import json
import logging
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at REAL NOT NULL,
    ended_at REAL,
    summary TEXT,
    centroid_embedding BLOB
);

CREATE TABLE IF NOT EXISTS findings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    created_at REAL NOT NULL,
    source TEXT NOT NULL,          -- 'local' or 'cloud'
    text TEXT NOT NULL,            -- the summary / suggestion text
    novelty REAL,
    relevance REAL,
    urgency REAL,
    importance REAL,
    app_name TEXT,
    estimated_duration_minutes INTEGER NOT NULL DEFAULT 25,
    source_apps TEXT NOT NULL DEFAULT '[]',
    deferred INTEGER NOT NULL DEFAULT 0,
    dismissed INTEGER NOT NULL DEFAULT 0,
    completed INTEGER NOT NULL DEFAULT 0,
    escalated INTEGER DEFAULT 0,   -- 1 if sent to cloud
    notified INTEGER DEFAULT 0,    -- 1 if a popup was shown
    FOREIGN KEY (session_id) REFERENCES sessions (id)
);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

ALERT_SENSITIVITIES = {"urgent", "important", "everything"}
_logger = logging.getLogger(__name__)
_DATABASE_TIMEOUT_SECONDS = 10


@contextmanager
def get_conn():
    conn = sqlite3.connect(DB_PATH, timeout=_DATABASE_TIMEOUT_SECONDS)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout = 10000")
        conn.execute("PRAGMA foreign_keys = ON")
        yield conn
        conn.commit()
    finally:
        conn.close()


def _initialize_schema():
    with get_conn() as conn:
        conn.executescript(SCHEMA)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(findings)")}
        migrations = {
            "app_name": "TEXT",
            "estimated_duration_minutes": "INTEGER NOT NULL DEFAULT 25",
            "source_apps": "TEXT NOT NULL DEFAULT '[]'",
            "deferred": "INTEGER NOT NULL DEFAULT 0",
            "dismissed": "INTEGER NOT NULL DEFAULT 0",
            "completed": "INTEGER NOT NULL DEFAULT 0",
        }
        for column, definition in migrations.items():
            if column not in columns:
                conn.execute(f"ALTER TABLE findings ADD COLUMN {column} {definition}")
        conn.execute("UPDATE findings SET importance = 0.0 WHERE importance IS NULL")
        conn.execute(
            "INSERT OR IGNORE INTO app_settings (key, value) VALUES (?, ?)",
            ("alert_sensitivity", "important"),
        )


def _preserve_corrupt_database(path: Path) -> Path:
    review_directory = path.parent / "_review"
    review_directory.mkdir(parents=True, exist_ok=True)
    timestamp = time.strftime("%Y%m%d-%H%M%S")
    backup_path = review_directory / f"{path.name}.{timestamp}.corrupt"
    path.replace(backup_path)
    for suffix in ("-wal", "-shm"):
        sidecar = Path(str(path) + suffix)
        if sidecar.exists():
            sidecar.replace(Path(str(backup_path) + suffix))
    return backup_path


def init_db():
    if DB_PATH != ":memory:":
        Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    try:
        _initialize_schema()
    except sqlite3.DatabaseError as error:
        error_text = str(error).lower()
        is_corruption = any(
            marker in error_text
            for marker in ("malformed", "not a database", "file is encrypted")
        )
        if not is_corruption or DB_PATH == ":memory:":
            raise
        backup_path = _preserve_corrupt_database(Path(DB_PATH))
        _logger.exception(
            "Preserved corrupt FocusLens database at %s; creating a fresh database",
            backup_path,
        )
        _initialize_schema()


def create_session(centroid_embedding_bytes: bytes) -> int:
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO sessions (started_at, centroid_embedding) VALUES (?, ?)",
            (time.time(), centroid_embedding_bytes),
        )
        return cur.lastrowid


def update_session_centroid(session_id: int, centroid_embedding_bytes: bytes):
    with get_conn() as conn:
        conn.execute(
            "UPDATE sessions SET centroid_embedding = ? WHERE id = ?",
            (centroid_embedding_bytes, session_id),
        )


def close_session(session_id: int, summary: str | None):
    with get_conn() as conn:
        conn.execute(
            "UPDATE sessions SET ended_at = ?, summary = ? WHERE id = ?",
            (time.time(), summary, session_id),
        )


def get_latest_open_session():
    """Returns the most recent session that hasn't been closed, or None."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM sessions WHERE ended_at IS NULL ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return dict(row) if row else None


def add_finding(session_id, source, text, novelty, relevance, urgency,
                 importance, escalated=False, notified=False, app_name=None,
                 estimated_duration_minutes=25, source_apps=None) -> int:
    if isinstance(source_apps, str):
        source_apps = [source_apps]
    source_apps = source_apps or ([app_name] if app_name else ["Unknown app"])
    source_apps_json = json.dumps(list(dict.fromkeys(source_apps)))
    importance = 0.0 if importance is None else importance
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO findings
               (session_id, created_at, source, text, novelty, relevance,
                urgency, importance, app_name, estimated_duration_minutes,
                source_apps, escalated, notified)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (session_id, time.time(), source, text, novelty, relevance,
             urgency, importance, app_name, max(1, int(estimated_duration_minutes)),
             source_apps_json, int(escalated), int(notified)),
        )
        return cur.lastrowid


def update_finding_state(finding_id, *, deferred=None, dismissed=None, completed=None):
    updates = []
    values = []
    if deferred is not None:
        updates.append("deferred = ?")
        values.append(int(deferred))
    if dismissed is not None:
        updates.append("dismissed = ?")
        values.append(int(dismissed))
    if completed is not None:
        updates.append("completed = ?")
        values.append(int(completed))
    if not updates:
        return
    values.append(finding_id)
    with get_conn() as conn:
        conn.execute(
            f"UPDATE findings SET {', '.join(updates)} WHERE id = ?", values
        )


def get_alert_sensitivity():
    with get_conn() as conn:
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = ?", ("alert_sensitivity",)
        ).fetchone()
    value = row["value"] if row else "important"
    return value if value in ALERT_SENSITIVITIES else "important"


def set_alert_sensitivity(value):
    if value not in ALERT_SENSITIVITIES:
        raise ValueError(f"Unsupported alert sensitivity: {value}")
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            ("alert_sensitivity", value),
        )


def set_runtime_status(component: str, message: str) -> None:
    key = f"runtime:{component}"
    with get_conn() as conn:
        current = conn.execute(
            "SELECT value FROM app_settings WHERE key = ?", (key,)
        ).fetchone()
        if message and current and current["value"] == message:
            return
        if not message and current is None:
            return
        if message:
            conn.execute(
                "INSERT INTO app_settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(message)),
            )
        else:
            conn.execute("DELETE FROM app_settings WHERE key = ?", (key,))


def get_runtime_status(component: str) -> str:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = ?",
            (f"runtime:{component}",),
        ).fetchone()
    return row["value"] if row else ""


def get_dashboard_findings():
    """All findings for the app- and priority-grouped web dashboard."""
    with get_conn() as conn:
        return [dict(row) for row in conn.execute(
            "SELECT * FROM findings ORDER BY created_at DESC"
        ).fetchall()]


def get_dashboard_data():
    """Sessions with their findings, most recent first — feeds the dashboard."""
    with get_conn() as conn:
        sessions = [dict(r) for r in conn.execute(
            """SELECT id, started_at, ended_at, summary
               FROM sessions ORDER BY id DESC LIMIT 50"""
        ).fetchall()]
        for s in sessions:
            s["findings"] = [dict(r) for r in conn.execute(
                "SELECT * FROM findings WHERE session_id = ? ORDER BY id DESC",
                (s["id"],),
            ).fetchall()]
        return sessions
