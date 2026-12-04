from __future__ import annotations

import sqlite3

from jerry.db import connect, init_db, migrate


def test_migrations_create_schema_and_are_idempotent(tmp_path):
    path = tmp_path / "nested" / "jerry.db"
    init_db(path)
    init_db(path)
    conn = connect(path)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {
        "records",
        "items",
        "warranties",
        "events",
        "inbox_questions",
        "ingested_dedup",
        "record_fts",
        "submissions",
        "schema_migrations",
    } <= tables
    assert conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == 2
    assert migrate(conn) == []


def test_wal_and_foreign_keys_enabled(tmp_path):
    init_db(tmp_path / "jerry.db")
    conn = connect(tmp_path / "jerry.db")
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_fts5_match_and_prefix(conn):
    conn.execute(
        "INSERT INTO record_fts (merchant, category, items, order_number, notes, occurred_date, "
        "record_id) VALUES ('Wawa', 'fuel', 'gasoline', '', '', '2026-11-30', 1)"
    )
    hits = conn.execute("SELECT record_id FROM record_fts WHERE record_fts MATCH '\"waw\"*'").fetchall()
    assert [h[0] for h in hits] == [1]


def test_check_constraints_reject_bad_values(conn):
    now = "2026-12-01T00:00:00+00:00"
    try:
        conn.execute(
            "INSERT INTO records (source_type, submitted_at, payment_last4, created_at, updated_at)"
            " VALUES ('text', ?, '12345678', ?, ?)",
            (now, now, now),
        )
    except sqlite3.IntegrityError:
        pass
    else:
        raise AssertionError("full card digits must not be storable")


def test_one_open_question_per_field(conn):
    now = "2026-12-01T00:00:00+00:00"
    conn.execute(
        "INSERT INTO records (source_type, submitted_at, created_at, updated_at) "
        "VALUES ('text', ?, ?, ?)",
        (now, now, now),
    )
    sql = (
        "INSERT INTO inbox_questions (record_id, field_path, prompt, created_at) "
        "VALUES (1, 'total', 'How much?', ?)"
    )
    conn.execute(sql, (now,))
    try:
        conn.execute(sql, (now,))
    except sqlite3.IntegrityError:
        pass
    else:
        raise AssertionError("duplicate open question allowed")
