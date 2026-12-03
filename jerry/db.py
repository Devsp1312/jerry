"""SQLite connection handling (WAL, foreign keys, FTS5) and migrations."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from importlib import resources
from pathlib import Path


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    # FastAPI runs a sync dependency's setup, the endpoint and its teardown on whichever worker
    # thread is free, so one request's connection can be touched by several threads (never at once).
    conn = sqlite3.connect(str(path), timeout=10.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    conn.execute("PRAGMA synchronous = NORMAL")
    if str(path) != ":memory:" and path.exists():
        try:
            path.chmod(0o600)
        except OSError:
            pass
    return conn


def _migration_files() -> list[tuple[int, str, str]]:
    found: list[tuple[int, str, str]] = []
    for entry in resources.files("jerry").joinpath("migrations").iterdir():
        match = re.fullmatch(r"(\d{4})_(.+)\.sql", entry.name)
        if match:
            found.append((int(match.group(1)), match.group(2), entry.read_text(encoding="utf-8")))
    return sorted(found)


def migrate(conn: sqlite3.Connection) -> list[int]:
    """Apply pending migrations atomically; returns the versions applied."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)"
    )
    conn.commit()
    applied = {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}
    newly: list[int] = []
    for version, name, sql in _migration_files():
        if version in applied:
            continue
        stamp = utcnow_iso()
        try:
            conn.executescript(
                "BEGIN;\n"
                f"{sql}\n"
                f"INSERT INTO schema_migrations (version, name, applied_at) "
                f"VALUES ({version}, '{name}', '{stamp}');\n"
                "COMMIT;"
            )
        except sqlite3.Error:
            if conn.in_transaction:
                conn.rollback()
            raise
        newly.append(version)
    return newly


def init_db(db_path: str | Path) -> None:
    conn = connect(db_path)
    try:
        migrate(conn)
    finally:
        conn.close()
