"""Answering and dismissing inbox questions."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from . import repository as repo
from .dates import is_plausible_purchase_date, resolve_date_expression
from .db import utcnow_iso
from .extraction import parse_money
from .privacy import apply_gate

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
        return _clean_text(value).upper()[:3]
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
