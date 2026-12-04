"""Persistence helpers for records, items, warranties, events, questions and the FTS index."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, datetime, timezone
from typing import Any

from .dates import add_months
from .db import utcnow_iso
from .extraction import ExtractedItem, NormalizedRecord
from .questions import QuestionSpec

RECORD_COLUMNS = (
    "merchant",
    "category",
    "occurred_date",
    "currency",
    "subtotal",
    "tax",
    "total",
    "order_number",
    "receipt_number",
    "payment_last4",
    "payment_network",
    "return_deadline",
    "delivery_status",
    "delivery_eta",
    "tracking_number",
)
ITEM_COLUMNS = ("name", "brand", "model", "sku", "serial_number", "notes")


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value else None


def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def insert_record(
    conn: sqlite3.Connection,
    record: NormalizedRecord,
    source_type: str,
    submitted_at: datetime,
) -> int:
    now = utcnow_iso()
    cursor = conn.execute(
        """
        INSERT INTO records (
            source_type, merchant, category, occurred_date, submitted_at, currency,
            subtotal, tax, total, order_number, receipt_number, payment_last4,
            payment_network, return_deadline, delivery_status, delivery_eta,
            tracking_number, extra_json, confidence, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            source_type,
            record.merchant,
            record.category,
            _iso(record.occurred_date),
            submitted_at.astimezone(timezone.utc).isoformat(timespec="microseconds"),
            record.currency,
            record.subtotal,
            record.tax,
            record.total,
            record.order_number,
            record.receipt_number,
            record.payment_last4,
            record.payment_network,
            _iso(record.return_deadline),
            record.delivery_status,
            _iso(record.delivery_eta),
            record.tracking_number,
            json.dumps(record.extra, separators=(",", ":")),
            record.confidence,
            now,
            now,
        ),
    )
    return int(cursor.lastrowid)


def insert_item(conn: sqlite3.Connection, record_id: int, item: ExtractedItem) -> int:
    cursor = conn.execute(
        """
        INSERT INTO items (record_id, name, brand, model, sku, quantity, unit_price,
                           serial_number, notes, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            record_id,
            item.name,
            item.brand,
            item.model,
            item.sku,
            item.quantity,
            item.unit_price,
            item.serial_number,
            item.notes,
            utcnow_iso(),
        ),
    )
    return int(cursor.lastrowid)


def insert_warranty(
    conn: sqlite3.Connection,
    item_id: int,
    duration_months: int | None,
    start: date | None,
    source: str,
    coverage_type: str = "manufacturer",
    source_url: str | None = None,
    verified: bool = False,
) -> int:
    end = add_months(start, duration_months) if start and duration_months else None
    cursor = conn.execute(
        """
        INSERT INTO warranties (item_id, duration_months, start_date, end_date, coverage_type,
                                source, source_url, verified, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            item_id,
            duration_months,
            _iso(start),
            _iso(end),
            coverage_type,
            source,
            source_url,
            int(verified),
            utcnow_iso(),
        ),
    )
    return int(cursor.lastrowid)


def insert_question(
    conn: sqlite3.Connection,
    record_id: int,
    spec: QuestionSpec,
    item_id: int | None = None,
) -> int | None:
    cursor = conn.execute(
        """
        INSERT OR IGNORE INTO inbox_questions
            (record_id, item_id, field_path, prompt, suggested_value, status, created_at)
        VALUES (?, ?, ?, ?, ?, 'open', ?)
        """,
        (record_id, item_id, spec.field_path, spec.prompt, spec.suggested_value, utcnow_iso()),
    )
    return int(cursor.lastrowid) if cursor.rowcount else None


def get_record(conn: sqlite3.Connection, record_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM records WHERE id = ? AND deleted_at IS NULL", (record_id,)
    ).fetchone()
    record = _row(row)
    if record is not None:
        record["extra"] = json.loads(record.pop("extra_json") or "{}")
    return record


def get_items(conn: sqlite3.Connection, record_id: int) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM items WHERE record_id = ? ORDER BY id", (record_id,))
    return [dict(r) for r in rows]


def get_warranties(conn: sqlite3.Connection, record_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT w.*, i.name AS item_name FROM warranties w
        JOIN items i ON i.id = w.item_id WHERE i.record_id = ? ORDER BY w.id
        """,
        (record_id,),
    )
    result = [dict(r) for r in rows]
    for w in result:
        w["verified"] = bool(w["verified"])
    return result


def get_events(conn: sqlite3.Connection, record_id: int) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM events WHERE record_id = ? ORDER BY id", (record_id,))
    result = [dict(r) for r in rows]
    for e in result:
        e["all_day"] = bool(e["all_day"])
    return result


def list_events(conn: sqlite3.Connection, state: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT e.*, r.merchant AS record_merchant FROM events e
        JOIN records r ON r.id = e.record_id
        WHERE e.sync_state = ? AND r.deleted_at IS NULL ORDER BY e.start_at, e.id
        """,
        (state,),
    )
    result = [dict(r) for r in rows]
    for e in result:
        e["all_day"] = bool(e["all_day"])
    return result


def settle_event(
    conn: sqlite3.Connection, event_id: int, state: str, calendar_event_id: str | None
) -> bool:
    """Mark a pending event synced or declined. False if it is missing or already settled."""
    with conn:
        cursor = conn.execute(
            "UPDATE events SET sync_state = ?, calendar_event_id = ?, updated_at = ? "
            "WHERE id = ? AND sync_state = 'pending_write'",
            (state, calendar_event_id, utcnow_iso(), event_id),
        )
    return cursor.rowcount == 1


def window_record_ids(
    conn: sqlite3.Connection, since: str, limit: int, offset: int
) -> tuple[list[int], int]:
    """Ids of live records dated on or after `since` (purchase date, else submission day)."""
    where = "deleted_at IS NULL AND COALESCE(occurred_date, substr(submitted_at, 1, 10)) >= ?"
    total = conn.execute(f"SELECT COUNT(*) FROM records WHERE {where}", (since,)).fetchone()[0]
    rows = conn.execute(
        f"SELECT id FROM records WHERE {where} "
        "ORDER BY COALESCE(occurred_date, substr(submitted_at, 1, 10)) DESC, id DESC "
        "LIMIT ? OFFSET ?",
        (since, limit, offset),
    ).fetchall()
    return [r["id"] for r in rows], total


def get_questions(conn: sqlite3.Connection, record_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM inbox_questions WHERE record_id = ? ORDER BY id", (record_id,)
    )
    return [dict(r) for r in rows]


def get_bundle(conn: sqlite3.Connection, record_id: int) -> dict[str, Any] | None:
    record = get_record(conn, record_id)
    if record is None:
        return None
    return {
        "record": record,
        "items": get_items(conn, record_id),
        "warranties": get_warranties(conn, record_id),
        "events": get_events(conn, record_id),
        "inbox_questions": get_questions(conn, record_id),
    }


def update_record_fields(conn: sqlite3.Connection, record_id: int, updates: dict[str, Any]) -> None:
    unknown = set(updates) - set(RECORD_COLUMNS)
    if unknown:
        raise ValueError(f"unknown record fields: {sorted(unknown)}")
    if not updates:
        return
    assignments = ", ".join(f"{column} = ?" for column in updates)
    conn.execute(
        f"UPDATE records SET {assignments}, updated_at = ? WHERE id = ?",
        (*updates.values(), utcnow_iso(), record_id),
    )


def update_item_fields(conn: sqlite3.Connection, item_id: int, updates: dict[str, Any]) -> None:
    unknown = set(updates) - set(ITEM_COLUMNS)
    if unknown:
        raise ValueError(f"unknown item fields: {sorted(unknown)}")
    if not updates:
        return
    assignments = ", ".join(f"{column} = ?" for column in updates)
    conn.execute(
        f"UPDATE items SET {assignments}, updated_at = ? WHERE id = ?",
        (*updates.values(), utcnow_iso(), item_id),
    )


def recompute_warranty_dates(conn: sqlite3.Connection, record_id: int) -> None:
    """Re-derive warranty start/end dates after the record's purchase date changes."""
    record = get_record(conn, record_id)
    if record is None:
        return
    start = date.fromisoformat(record["occurred_date"]) if record["occurred_date"] else None
    for warranty in get_warranties(conn, record_id):
        months = warranty["duration_months"]
        end = add_months(start, months) if start and months else None
        conn.execute(
            "UPDATE warranties SET start_date = ?, end_date = ?, updated_at = ? WHERE id = ?",
            (_iso(start), _iso(end), utcnow_iso(), warranty["id"]),
        )


def sync_events(conn: sqlite3.Connection, record_id: int) -> None:
    """Rebuild pending calendar proposals; synced or declined events are left alone."""
    record = get_record(conn, record_id)
    if record is None:
        return
    label = record["merchant"] or "purchase"
    wanted: list[tuple[str, int | None, str, str]] = []
    if record["delivery_eta"]:
        wanted.append(("delivery", None, f"Delivery: {label}", record["delivery_eta"]))
    if record["return_deadline"]:
        wanted.append(("return_deadline", None, f"Return deadline: {label}", record["return_deadline"]))
    for warranty in get_warranties(conn, record_id):
        if warranty["end_date"]:
            wanted.append(
                (
                    "warranty_expiry",
                    warranty["item_id"],
                    f"Warranty ends: {warranty['item_name']}",
                    warranty["end_date"],
                )
            )

    settled = {
        (row["event_type"], row["item_id"])
        for row in conn.execute(
            "SELECT event_type, item_id FROM events WHERE record_id = ? "
            "AND sync_state IN ('synced', 'declined')",
            (record_id,),
        )
    }
    conn.execute(
        "DELETE FROM events WHERE record_id = ? AND sync_state = 'pending_write'", (record_id,)
    )
    for event_type, item_id, title, start_at in wanted:
        if (event_type, item_id) in settled:
            continue
        conn.execute(
            """
            INSERT INTO events (record_id, item_id, event_type, title, start_at, all_day,
                                sync_state, updated_at)
            VALUES (?, ?, ?, ?, ?, 1, 'pending_write', ?)
            """,
            (record_id, item_id, event_type, title, start_at, utcnow_iso()),
        )


def reindex_record(conn: sqlite3.Connection, record_id: int) -> None:
    conn.execute("DELETE FROM record_fts WHERE record_id = ?", (record_id,))
    record = get_record(conn, record_id)
    if record is None:
        return
    items = get_items(conn, record_id)
    item_text = " ; ".join(
        " ".join(filter(None, (i["name"], i["brand"], i["model"], i["sku"]))) for i in items
    )
    notes = " ".join(filter(None, (i["notes"] for i in items)))
    extra = " ".join(str(v) for v in record["extra"].values() if isinstance(v, (str, int, float)))
    conn.execute(
        """
        INSERT INTO record_fts (merchant, category, items, order_number, notes, occurred_date,
                                record_id)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            record["merchant"] or "",
            (record["category"] or "").replace("_", " "),
            item_text,
            record["order_number"] or "",
            f"{notes} {extra}".strip(),
            record["occurred_date"] or "",
            record_id,
        ),
    )


def pending_open_questions(conn: sqlite3.Connection, status: str = "open") -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT q.*, r.merchant AS record_merchant, r.occurred_date AS record_occurred_date
        FROM inbox_questions q JOIN records r ON r.id = q.record_id
        WHERE q.status = ? AND r.deleted_at IS NULL ORDER BY q.created_at, q.id
        """,
        (status,),
    )
    return [dict(r) for r in rows]


def insert_submission(
    conn: sqlite3.Connection,
    *,
    submitted_at: datetime,
    source_type: str,
    status: str,
    record_id: int | None = None,
    note: str | None = None,
    preview: str | None = None,
    input_chars: int | None = None,
    error_kind: str | None = None,
) -> int:
    with conn:
        cursor = conn.execute(
            """
            INSERT INTO submissions (submitted_at, source_type, status, record_id, note, preview,
                                     input_chars, error_kind, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                submitted_at.astimezone(timezone.utc).isoformat(timespec="microseconds"),
                source_type,
                status,
                record_id,
                note,
                preview,
                input_chars,
                error_kind,
                utcnow_iso(),
            ),
        )
    return int(cursor.lastrowid)


def list_submissions(
    conn: sqlite3.Connection, limit: int, offset: int
) -> tuple[list[dict[str, Any]], int, int]:
    """Newest first. Returns (rows, total, latest_id)."""
    total, latest = conn.execute("SELECT COUNT(*), COALESCE(MAX(id), 0) FROM submissions").fetchone()
    rows = conn.execute(
        "SELECT * FROM submissions ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset)
    ).fetchall()
    return [dict(r) for r in rows], total, latest


_FTS_TOKEN = re.compile(r"[\w]+", re.UNICODE)


def fts_terms(query: str) -> list[str]:
    return [t.lower() for t in _FTS_TOKEN.findall(query)]
