"""Answering and dismissing inbox questions."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from . import repository as repo
from .dates import add_months, is_plausible_purchase_date, resolve_date_expression
from .currency import normalize_currency
from .db import utcnow_iso
from .extraction import parse_money
from .privacy import apply_gate
from .warranty_text import parse_duration_months

DATE_FIELDS = {"occurred_date", "return_deadline", "delivery_eta"}
MONEY_FIELDS = {"subtotal", "tax", "total"}
TEXT_FIELDS = {
    "merchant",
    "category",
    "currency",
    "order_number",
    "receipt_number",
    "payment_network",
    "delivery_status",
    "tracking_number",
}


class InboxNotFound(LookupError):
    pass


class InboxConflict(RuntimeError):
    pass


class InboxValidation(ValueError):
    pass


def _clean_text(value: str) -> str:
    text = value.strip()
    if not text:
        raise InboxValidation("answer cannot be empty")
    gated = apply_gate(text)
    if gated.rejected or gated.masked:
        raise InboxValidation("answer looks like excluded data (card, account or ID numbers)")
    return text


def _parse_record_value(
    field_path: str, value: str, submitted_at: datetime, tz: ZoneInfo
) -> Any:
    if field_path in DATE_FIELDS:
        prefer = "past" if field_path == "occurred_date" else "future"
        parsed = resolve_date_expression(value, submitted_at, tz, prefer)
        if parsed is None:
            raise InboxValidation("could not understand that date; try YYYY-MM-DD")
        if field_path == "occurred_date" and not is_plausible_purchase_date(
            parsed, submitted_at, tz
        ):
            raise InboxValidation("that date is not plausible for a purchase")
        return parsed.isoformat()
    if field_path in MONEY_FIELDS:
        amount = parse_money(value)
        if amount is None or amount < 0:
            raise InboxValidation("could not understand that amount")
        return amount
    if field_path == "payment_last4":
        digits = "".join(ch for ch in value if ch.isdigit())
        if len(digits) != 4:
            raise InboxValidation("provide only the last four digits")
        return digits
    if field_path == "currency":
        code = normalize_currency(_clean_text(value))
        if code is None:
            raise InboxValidation("currency must be USD or INR")
        return code
    if field_path in TEXT_FIELDS:
        return _clean_text(value)
    raise InboxValidation(f"field {field_path!r} cannot be answered")


def _load_open(conn: sqlite3.Connection, question_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM inbox_questions WHERE id = ?", (question_id,)).fetchone()
    if row is None:
        raise InboxNotFound(f"question {question_id} not found")
    if row["status"] != "open":
        raise InboxConflict(f"question {question_id} is already {row['status']}")
    return row


def _set_user_warranty(
    conn: sqlite3.Connection, record: dict[str, Any], item_id: int, months: int
) -> None:
    start = date.fromisoformat(record["occurred_date"]) if record["occurred_date"] else None
    existing = conn.execute(
        "SELECT id FROM warranties WHERE item_id = ? ORDER BY id LIMIT 1", (item_id,)
    ).fetchone()
    if existing is None:
        repo.insert_warranty(conn, item_id, months, start, source="user", verified=True)
        return
    end = add_months(start, months) if start else None
    conn.execute(
        "UPDATE warranties SET duration_months = ?, start_date = ?, end_date = ?, source = 'user', "
        "source_url = NULL, verified = 1, updated_at = ? WHERE id = ?",
        (months, start.isoformat() if start else None, end.isoformat() if end else None,
         utcnow_iso(), existing["id"]),
    )


def answer_question(
    conn: sqlite3.Connection, question_id: int, value: str, tz: ZoneInfo
) -> dict[str, Any]:
    question = _load_open(conn, question_id)
    record = repo.get_record(conn, question["record_id"])
    if record is None:
        raise InboxNotFound("the record for this question no longer exists")
    field_path: str = question["field_path"]
    submitted_at = datetime.fromisoformat(record["submitted_at"])

    with conn:
        if field_path.startswith("item."):
            column = field_path.split(".", 1)[1]
            if column not in repo.ITEM_COLUMNS or question["item_id"] is None:
                raise InboxValidation(f"field {field_path!r} cannot be answered")
            repo.update_item_fields(conn, question["item_id"], {column: _clean_text(value)})
        elif field_path == "warranty_months":
            months = parse_duration_months(value)
            if months is None or question["item_id"] is None:
                raise InboxValidation('could not understand that length; try "2 years" or "18 months"')
            _set_user_warranty(conn, record, question["item_id"], months)
        else:
            parsed = _parse_record_value(field_path, value, submitted_at, tz)
            repo.update_record_fields(conn, record["id"], {field_path: parsed})
            if field_path == "occurred_date":
                repo.recompute_warranty_dates(conn, record["id"])
        conn.execute(
            "UPDATE inbox_questions SET status = 'answered', answer = ?, answered_at = ? "
            "WHERE id = ?",
            (value.strip(), utcnow_iso(), question_id),
        )
        repo.sync_events(conn, record["id"])
        repo.reindex_record(conn, record["id"])
    return repo.get_bundle(conn, record["id"]) or {}


def dismiss_question(conn: sqlite3.Connection, question_id: int) -> None:
    _load_open(conn, question_id)
    with conn:
        conn.execute(
            "UPDATE inbox_questions SET status = 'dismissed', answered_at = ? WHERE id = ?",
            (utcnow_iso(), question_id),
        )
