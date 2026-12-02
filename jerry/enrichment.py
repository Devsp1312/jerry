"""Warranty enrichment through a scrubbed, read-only web lookup.

Only the query "{brand} {model} {product} warranty length" may leave the machine. It is
built from an explicit allowlist (brand, model, product name), never contains merchant,
price, dates, order IDs or any personal detail, and every outbound query is logged locally.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from typing import Protocol

from .db import utcnow_iso
from .privacy import apply_gate

NON_DURABLE_CATEGORIES = {
    "groceries",
    "dining",
    "fuel",
    "services",
    "automotive_service",
    "health_and_beauty",
    "travel",
    "entertainment",
}
_SAFE_CHARS = re.compile(r"[^A-Za-z0-9 .+/&'-]")
_MAX_PART = 60


@dataclass(frozen=True)
class WarrantyLookupResult:
    duration_months: int
    source_url: str | None = None
    confidence: str = "medium"  # "high", "medium" or "low"


class WarrantyLookup(Protocol):
    """Read-only lookup. Implementations must only perform information retrieval."""

    def lookup(self, query: str) -> WarrantyLookupResult | None: ...


class NullWarrantyLookup:
    """Default backend: web lookups are not configured, so nothing leaves the machine."""

    def lookup(self, query: str) -> WarrantyLookupResult | None:
        return None


def _scrub_part(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = _SAFE_CHARS.sub(" ", value)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()[:_MAX_PART].strip()
    if not cleaned:
        return None
    if "@" in value or re.search(r"\d{9,}", cleaned.replace(" ", "")):
        return None
    if apply_gate(cleaned).rejected:
        return None
    return cleaned


def build_warranty_query(brand: str | None, model: str | None, product: str | None) -> str | None:
    """Return the allowlisted query, or None when there is not enough to look up."""
    brand_part, model_part, product_part = _scrub_part(brand), _scrub_part(model), _scrub_part(product)
    if not brand_part or not (model_part or product_part):
        return None
    parts = [brand_part, model_part, product_part]
    seen: set[str] = set()
    unique: list[str] = []
    for part in parts:
        if part and part.lower() not in seen:
            seen.add(part.lower())
            unique.append(part)
    return " ".join(unique + ["warranty length"])


def is_durable(category: str | None) -> bool:
    return (category or "").lower() not in NON_DURABLE_CATEGORIES


def log_egress(conn: sqlite3.Connection, query: str, outcome: str) -> None:
    conn.execute(
        "INSERT INTO egress_log (logged_at, query, outcome) VALUES (?, ?, ?)",
        (utcnow_iso(), query, outcome),
    )
    conn.commit()


@dataclass(frozen=True)
class LookupOutcome:
    """What one lookup attempt did. `status` is skipped, error, not_found or found."""

    status: str
    result: WarrantyLookupResult | None = None


def run_warranty_lookup(
    conn: sqlite3.Connection,
    lookup: WarrantyLookup,
    enabled: bool,
    brand: str | None,
    model: str | None,
    product: str | None,
) -> LookupOutcome:
    """Run one scrubbed lookup and log the query. Nothing is sent unless `status != "skipped"`."""
    if not enabled or isinstance(lookup, NullWarrantyLookup):
        return LookupOutcome("skipped")
    query = build_warranty_query(brand, model, product)
    if query is None:
        return LookupOutcome("skipped")
    try:
        result = lookup.lookup(query)
    except Exception:  # noqa: BLE001 - a flaky web backend must never break ingestion
        log_egress(conn, query, "error")
        return LookupOutcome("error")
    if result is not None and not 0 < result.duration_months <= 600:
        result = None
    log_egress(conn, query, "found" if result else "not_found")
    return LookupOutcome("found" if result else "not_found", result)


def lookup_warranty(
    conn: sqlite3.Connection,
    lookup: WarrantyLookup,
    enabled: bool,
    brand: str | None,
    model: str | None,
    product: str | None,
) -> WarrantyLookupResult | None:
    """Run one scrubbed lookup. Returns None when disabled, unscrubbable, or not found."""
    return run_warranty_lookup(conn, lookup, enabled, brand, model, product).result
