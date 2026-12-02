"""IMAP ingestion worker skeleton.

Dev forwards order emails to a dedicated mailbox/folder. This worker polls that single
folder read-only, skips messages whose Message-ID was already ingested, converts the body
to text in memory, hands the text to the same pipeline as typed submissions, and drops the
raw message. Raw emails and attachments are never written to disk or the database.

Not implemented yet: PDF/attachment text extraction and Keychain-backed credentials.
"""

from __future__ import annotations

import hashlib
import imaplib
import logging
import secrets
import sqlite3
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from email import message_from_bytes, policy
from email.message import EmailMessage
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Callable, Protocol

from .config import ConfigError, Settings
from .db import connect, init_db, utcnow_iso
from .llm import LLMUnavailable, OllamaClient
from .pipeline import Pipeline

log = logging.getLogger(__name__)

HEADER_FIELDS = "(MESSAGE-ID DATE FROM SUBJECT)"


class Mailbox(Protocol):
    def list_uids(self, since: date) -> list[str]: ...
    def fetch_headers(self, uid: str) -> bytes: ...
    def fetch_message(self, uid: str) -> bytes: ...
    def close(self) -> None: ...


class ImapMailbox:
    """Read-only IMAP access to one folder (BODY.PEEK, EXAMINE: no flags are changed)."""

    def __init__(self, settings: Settings) -> None:
        if not (settings.imap_host and settings.imap_user and settings.imap_password):
            raise ConfigError("JERRY_IMAP_HOST, JERRY_IMAP_USER and JERRY_IMAP_PASSWORD are required")
        self._imap = imaplib.IMAP4_SSL(settings.imap_host, settings.imap_port)
        self._imap.login(settings.imap_user, settings.imap_password)
        status, _ = self._imap.select(f'"{settings.imap_folder}"', readonly=True)
        if status != "OK":
            raise ConfigError(f"IMAP folder {settings.imap_folder!r} could not be opened")

    def list_uids(self, since: date) -> list[str]:
        stamp = since.strftime("%d-%b-%Y")
        status, data = self._imap.uid("SEARCH", None, f"SINCE {stamp}")
        if status != "OK" or not data or not data[0]:
            return []
        return [uid.decode() for uid in data[0].split()]

    def _fetch(self, uid: str, spec: str) -> bytes:
        status, data = self._imap.uid("FETCH", uid, spec)
        if status != "OK" or not data:
            raise imaplib.IMAP4.error(f"fetch failed for uid {uid}")
        for part in data:
            if isinstance(part, tuple):
                return part[1]
        raise imaplib.IMAP4.error(f"empty fetch for uid {uid}")

    def fetch_headers(self, uid: str) -> bytes:
        return self._fetch(uid, f"(BODY.PEEK[HEADER.FIELDS {HEADER_FIELDS}])")

    def fetch_message(self, uid: str) -> bytes:
        return self._fetch(uid, "(BODY.PEEK[])")

    def close(self) -> None:
        try:
            self._imap.logout()
        except (imaplib.IMAP4.error, OSError):
            pass


def get_salt(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT value FROM meta WHERE key = 'dedup_salt'").fetchone()
    if row:
        return row["value"]
    salt = secrets.token_hex(16)
    with conn:
        conn.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('dedup_salt', ?)", (salt,))
    return conn.execute("SELECT value FROM meta WHERE key = 'dedup_salt'").fetchone()["value"]


def message_hash(salt: str, header_bytes: bytes) -> str:
    """Salted SHA-256 of the Message-ID (falls back to Date|From|Subject if it is missing)."""
    headers = message_from_bytes(header_bytes, policy=policy.default)
    message_id = str(headers.get("Message-ID") or "").strip().strip("<>").lower()
    if message_id:
        material = f"msgid:{message_id}"
    else:
        parts = (str(headers.get(h) or "") for h in ("Date", "From", "Subject"))
        material = "noid:" + "|".join(parts)
    return hashlib.sha256(f"{salt}:{material}".encode("utf-8")).hexdigest()


def is_seen(conn: sqlite3.Connection, digest: str) -> bool:
    return conn.execute("SELECT 1 FROM ingested_dedup WHERE message_hash = ?", (digest,)).fetchone() is not None


def mark_seen(conn: sqlite3.Connection, digest: str) -> None:
    with conn:
        conn.execute(
            "INSERT OR IGNORE INTO ingested_dedup (message_hash, ingested_at) VALUES (?, ?)",
            (digest, utcnow_iso()),
        )


class _TextExtractor(HTMLParser):
    _BLOCK = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "table"}
    _SKIP = {"script", "style", "head"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._SKIP:
            self._skip_depth += 1
        elif tag in self._BLOCK:
            self.parts.append("\n")
        elif tag in {"td", "th"}:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP and self._skip_depth:
            self._skip_depth -= 1
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    parser = _TextExtractor()
    parser.feed(html)
    lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
    return "\n".join(line for line in lines if line)


def message_to_text(raw: bytes) -> tuple[str, datetime | None]:
    """Return (plain text of the message body with subject, Date header) from raw bytes."""
    message = message_from_bytes(raw, policy=policy.default)
    assert isinstance(message, EmailMessage)
    body_part = message.get_body(preferencelist=("plain", "html"))
    body = ""
    if body_part is not None:
        content = body_part.get_content()
        body = html_to_text(content) if body_part.get_content_type() == "text/html" else content
    subject = str(message.get("Subject") or "").strip()
    text = f"Subject: {subject}\n{body}".strip() if subject else body.strip()
    sent_at: datetime | None = None
    try:
        parsed = parsedate_to_datetime(str(message.get("Date")))
        sent_at = parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        sent_at = None
    return text, sent_at


@dataclass
class WorkerStats:
    seen: int = 0
    ingested: int = 0
    duplicates: int = 0
    excluded: int = 0
    empty: int = 0
    failed: int = 0


class EmailIngestWorker:
    def __init__(
        self,
        settings: Settings,
        pipeline: Pipeline,
        mailbox_factory: Callable[[], Mailbox],
    ) -> None:
        self._settings = settings
        self._pipeline = pipeline
        self._mailbox_factory = mailbox_factory

    def run_once(self, conn: sqlite3.Connection, today: date | None = None) -> WorkerStats:
        stats = WorkerStats()
        today = today or datetime.now(timezone.utc).date()
        since = today - timedelta(days=self._settings.imap_lookback_days)
        salt = get_salt(conn)
        mailbox = self._mailbox_factory()
        try:
            for uid in mailbox.list_uids(since):
                stats.seen += 1
                digest = message_hash(salt, mailbox.fetch_headers(uid))
                if is_seen(conn, digest):
                    stats.duplicates += 1
                    continue
                try:
                    self._ingest_one(conn, mailbox, uid, digest, stats)
                except LLMUnavailable:
                    log.warning("local model unavailable; stopping this poll")
                    stats.failed += 1
                    break
                except Exception as exc:  # noqa: BLE001 - one bad email must not stop the batch
                    log.warning("could not ingest a message: %s", exc.__class__.__name__)
                    stats.failed += 1
        finally:
            mailbox.close()
        return stats

    def _ingest_one(
        self, conn: sqlite3.Connection, mailbox: Mailbox, uid: str, digest: str, stats: WorkerStats
    ) -> None:
        raw = mailbox.fetch_message(uid)
        text, sent_at = message_to_text(raw)
        del raw
        if not text.strip():
            stats.empty += 1
            mark_seen(conn, digest)
            return
        result = self._pipeline.ingest_text(conn, text, sent_at, source_type="email")
        if result.status == "stored":
            stats.ingested += 1
        else:
            stats.excluded += 1
        mark_seen(conn, digest)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = Settings.from_env()
    init_db(settings.db_path)
    worker = EmailIngestWorker(
        settings, Pipeline(settings, OllamaClient(settings)), lambda: ImapMailbox(settings)
    )
    while True:
        conn = connect(settings.db_path)
        try:
            stats = worker.run_once(conn)
            log.info("poll done: %s", stats)
        except (imaplib.IMAP4.error, OSError) as exc:
            log.warning("IMAP poll failed: %s", exc.__class__.__name__)
        finally:
            conn.close()
        time.sleep(settings.imap_poll_interval_s)


if __name__ == "__main__":
    main()
