"""Submission pipeline: gate -> extract -> persist -> enrich -> inbox questions."""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone

from . import repository as repo
from .config import Settings
from .enrichment import WarrantyLookup, is_durable, run_warranty_lookup
from .extraction import (
    ExcludedContent,
    ExtractionError,
    Extractor,
    NormalizedRecord,
    NothingToRecord,
)
from .intent import NOTHING_REPLY, classify
from .llm import LLMClient, LLMError, LLMUnavailable
from .privacy import SKIPPED_NOTE, apply_gate
from .questions import build_questions, warranty_question
from .searxng import build_warranty_lookup

log = logging.getLogger(__name__)

SOURCE_TYPES = {"email", "upload", "text", "chat"}


@dataclass
class IngestResult:
    status: str
    record_id: int | None = None
    note: str | None = None
    warnings: list[str] = field(default_factory=list)
    excluded_reasons: list[str] = field(default_factory=list)
    preview: str | None = None


PREVIEW_CHARS = 120


def _preview(text: str) -> str:
    return " ".join(text.split())[:PREVIEW_CHARS]


def _error_kind(exc: Exception) -> str:
    if isinstance(exc, LLMUnavailable):
        return "model_unavailable"
    if isinstance(exc, LLMError):
        return "model_error"
    if isinstance(exc, ExtractionError):
        return "extraction_failed"
    return "internal_error"


class Pipeline:
    def __init__(
        self,
        settings: Settings,
        llm: LLMClient,
        lookup: WarrantyLookup | None = None,
    ) -> None:
        self._settings = settings
        self._extractor = Extractor(
            llm,
            settings.default_currency,
            max_chars=settings.max_extract_chars,
            max_lines=settings.max_extract_lines,
            budget_s=settings.extract_budget_s,
        )
        self._lookup = lookup or build_warranty_lookup(settings)

    def ingest_text(
        self,
        conn: sqlite3.Connection,
        text: str,
        submitted_at: datetime | None = None,
        source_type: str = "text",
    ) -> IngestResult:
        """Run the pipeline and leave one text-free row in `submissions` for every outcome."""
        try:
            result = self._ingest(conn, text, submitted_at, source_type)
        except Exception as exc:
            self._log_submission(
                conn, submitted_at, source_type, "error", len(text), error_kind=_error_kind(exc)
            )
            raise
        self._log_submission(
            conn,
            submitted_at,
            source_type,
            "stored" if result.status == "stored" else result.status,
            len(text),
            record_id=result.record_id,
            note=result.note,
            preview=result.preview,
        )
        return result

    def _log_submission(
        self,
        conn: sqlite3.Connection,
        submitted_at: datetime | None,
        source_type: str,
        status: str,
        input_chars: int,
        **fields: object,
    ) -> None:
        if source_type not in SOURCE_TYPES:
            return
        when = submitted_at or datetime.now(timezone.utc)
        if when.tzinfo is None:
            when = when.replace(tzinfo=self._settings.tz)
        try:
            repo.insert_submission(
                conn,
                submitted_at=when,
                source_type=source_type,
                status=status,
                input_chars=input_chars,
                **fields,
            )
        except sqlite3.Error as exc:
            log.warning("could not log submission: %s", exc.__class__.__name__)

    def _ingest(
        self,
        conn: sqlite3.Connection,
        text: str,
        submitted_at: datetime | None = None,
        source_type: str = "text",
    ) -> IngestResult:
        if source_type not in SOURCE_TYPES:
            raise ValueError(f"unknown source_type {source_type!r}")
        tz = self._settings.tz
        if submitted_at is None:
            submitted_at = datetime.now(timezone.utc)
        elif submitted_at.tzinfo is None:
            submitted_at = submitted_at.replace(tzinfo=tz)
        submitted_at = submitted_at.astimezone(timezone.utc)

        gated = apply_gate(text[: self._settings.max_input_chars])
        if gated.rejected:
            log.info("skipped excluded input: %s", ",".join(gated.reasons))
            return IngestResult(
                status="skipped_excluded", note=SKIPPED_NOTE, excluded_reasons=gated.reasons
            )

        intent = classify(gated.text)
        if intent.kind != "record":
            status = "question" if intent.kind == "question" else "nothing_to_record"
            return IngestResult(status=status, note=intent.reply, preview=_preview(gated.text))

        try:
            normalized = self._extractor.extract(
                gated.text, submitted_at, tz, gated.card_last4, gated.card_network
            )
        except ExcludedContent:
            return IngestResult(status="skipped_excluded", note=SKIPPED_NOTE)
        except NothingToRecord:
            return IngestResult(status="nothing_to_record", note=NOTHING_REPLY)

        record_id = self._persist(conn, normalized, source_type, submitted_at)
        self._enrich(conn, record_id, normalized)
        return IngestResult(status="stored", record_id=record_id, warnings=normalized.warnings)

    def _persist(
        self,
        conn: sqlite3.Connection,
        normalized: NormalizedRecord,
        source_type: str,
        submitted_at: datetime,
    ) -> int:
        with conn:
            record_id = repo.insert_record(conn, normalized, source_type, submitted_at)
            for item in normalized.items:
                item_id = repo.insert_item(conn, record_id, item)
                if item.warranty_months:
                    repo.insert_warranty(
                        conn,
                        item_id,
                        item.warranty_months,
                        normalized.occurred_date,
                        source="receipt",
                    )
            for spec in build_questions(normalized, self._settings.confidence_threshold):
                repo.insert_question(conn, record_id, spec)
            repo.sync_events(conn, record_id)
            repo.reindex_record(conn, record_id)
        return record_id

    def _enrich(self, conn: sqlite3.Connection, record_id: int, normalized: NormalizedRecord) -> None:
        if not self._settings.web_lookup_enabled or not is_durable(normalized.category):
            return
        covered = {w["item_id"] for w in repo.get_warranties(conn, record_id)}
        added = False
        for item in repo.get_items(conn, record_id):
            if item["id"] in covered or not item["brand"]:
                continue
            outcome = run_warranty_lookup(
                conn,
                self._lookup,
                self._settings.web_lookup_enabled,
                item["brand"],
                item["model"],
                item["name"],
            )
            result = outcome.result
            if outcome.status in {"skipped", "error"}:
                continue
            if result is None or result.confidence == "low":
                with conn:
                    repo.insert_question(
                        conn, record_id, warranty_question(item, result), item_id=item["id"]
                    )
                continue
            with conn:
                repo.insert_warranty(
                    conn,
                    item["id"],
                    result.duration_months,
                    normalized.occurred_date,
                    source="web_lookup",
                    source_url=result.source_url,
                    verified=False,
                )
            added = True
        if added:
            with conn:
                repo.sync_events(conn, record_id)
