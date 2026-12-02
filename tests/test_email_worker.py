from __future__ import annotations

from datetime import date
from email.message import EmailMessage

from jerry import repository as repo
from jerry.email_worker import (
    EmailIngestWorker,
    get_salt,
    html_to_text,
    message_hash,
    message_to_text,
)
from jerry.llm import LLMUnavailable, MockLLMClient
from jerry.pipeline import Pipeline
from tests.conftest import oil_change_json


def build_email(message_id: str | None, body: str = "Order shipped. Total $20", html: str | None = None,
                subject: str = "Your order") -> bytes:
    msg = EmailMessage()
    if message_id is not None:
        msg["Message-ID"] = message_id
    msg["Subject"] = subject
    msg["From"] = "orders@shop.example"
    msg["Date"] = "Tue, 01 Dec 2026 21:00:00 -0500"
    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype="html")
    return msg.as_bytes()


class FakeMailbox:
    def __init__(self, messages: dict[str, bytes]):
        self.messages = messages
        self.full_fetches: list[str] = []
        self.closed = False
        self.since: date | None = None

    def list_uids(self, since):
        self.since = since
        return list(self.messages)

    def fetch_headers(self, uid):
        raw = self.messages[uid]
        head, _, _ = raw.partition(b"\n\n")
        return head

    def fetch_message(self, uid):
        self.full_fetches.append(uid)
        return self.messages[uid]

    def close(self):
        self.closed = True


def make_worker(settings, llm, mailbox):
    return EmailIngestWorker(settings, Pipeline(settings, llm), lambda: mailbox)


def test_ingests_new_messages_and_records_source_type(settings, conn):
    llm = MockLLMClient(json_responses=[oil_change_json(occurred_date_text=None, occurred_date="2026-11-30")])
    mailbox = FakeMailbox({"1": build_email("<abc@shop.example>")})
    stats = make_worker(settings, llm, mailbox).run_once(conn, today=date(2026, 12, 2))
    assert (stats.seen, stats.ingested, stats.duplicates, stats.failed) == (1, 1, 0, 0)
    assert mailbox.closed
    assert mailbox.since == date(2026, 11, 2)
    assert repo.get_record(conn, 1)["source_type"] == "email"
    assert conn.execute("SELECT COUNT(*) FROM ingested_dedup").fetchone()[0] == 1
    assert "Subject: Your order" in llm.calls[0][2]


def test_message_id_deduplication_across_runs_and_uids(settings, conn):
    llm = MockLLMClient(json_responses=[oil_change_json(), oil_change_json()])
    first = FakeMailbox({"1": build_email("<same@shop.example>")})
    make_worker(settings, llm, first).run_once(conn)
    again = FakeMailbox({"1": build_email("<same@shop.example>"), "7": build_email("<SAME@shop.example>")})
    stats = make_worker(settings, llm, again).run_once(conn)
    assert stats.duplicates == 2 and stats.ingested == 0
    assert again.full_fetches == []
    assert conn.execute("SELECT COUNT(*) FROM records").fetchone()[0] == 1


def test_distinct_message_ids_are_both_ingested(settings, conn):
    llm = MockLLMClient(json_responses=[oil_change_json(), oil_change_json()])
    mailbox = FakeMailbox({"1": build_email("<a@x>"), "2": build_email("<b@x>")})
    stats = make_worker(settings, llm, mailbox).run_once(conn)
    assert stats.ingested == 2


def test_dedup_stores_only_salted_hash(settings, conn):
    llm = MockLLMClient(json_responses=[oil_change_json()])
    make_worker(settings, llm, FakeMailbox({"1": build_email("<secret-id@shop.example>")})).run_once(conn)
    stored = conn.execute("SELECT message_hash FROM ingested_dedup").fetchone()[0]
    assert len(stored) == 64 and "secret-id" not in stored
    assert stored == message_hash(get_salt(conn), build_email("<secret-id@shop.example>"))
    assert message_hash("other-salt", build_email("<secret-id@shop.example>")) != stored


def test_missing_message_id_falls_back_to_headers(settings):
    a = message_hash("s", build_email(None, subject="One"))
    assert a == message_hash("s", build_email(None, subject="One"))
    assert a != message_hash("s", build_email(None, subject="Two"))


def test_excluded_email_is_dropped_but_marked_seen(settings, conn):
    llm = MockLLMClient()
    mailbox = FakeMailbox({"1": build_email("<bank@x>", body="Your bank statement. Routing number 021000021")})
    stats = make_worker(settings, llm, mailbox).run_once(conn)
    assert stats.excluded == 1 and stats.ingested == 0 and llm.calls == []
    assert conn.execute("SELECT COUNT(*) FROM records").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM ingested_dedup").fetchone()[0] == 1


def test_model_outage_stops_poll_and_leaves_message_for_retry(settings, conn):
    llm = MockLLMClient(json_responses=[LLMUnavailable("down")])
    mailbox = FakeMailbox({"1": build_email("<a@x>"), "2": build_email("<b@x>")})
    stats = make_worker(settings, llm, mailbox).run_once(conn)
    assert stats.failed == 1 and stats.ingested == 0
    assert mailbox.full_fetches == ["1"]
    assert conn.execute("SELECT COUNT(*) FROM ingested_dedup").fetchone()[0] == 0
    llm.json_responses.extend([oil_change_json(), oil_change_json()])
    assert make_worker(settings, llm, mailbox).run_once(conn).ingested == 2


def test_one_bad_message_does_not_block_the_rest(settings, conn):
    llm = MockLLMClient(json_responses=["garbage", "garbage", oil_change_json()])
    mailbox = FakeMailbox({"1": build_email("<a@x>"), "2": build_email("<b@x>")})
    stats = make_worker(settings, llm, mailbox).run_once(conn)
    assert (stats.failed, stats.ingested) == (1, 1)


def test_html_only_email_is_converted_to_text():
    html = "<html><head><style>p{}</style></head><body><p>Order <b>#123</b></p><table><tr><td>TV</td><td>$99</td></tr></table></body></html>"
    msg = EmailMessage()
    msg["Subject"] = "Receipt"
    msg["Date"] = "Tue, 01 Dec 2026 21:00:00 -0500"
    msg.set_content(html, subtype="html")
    text, sent_at = message_to_text(msg.as_bytes())
    assert "Order #123" in text and "TV $99" in text and "p{}" not in text
    assert sent_at is not None and sent_at.utcoffset().total_seconds() == -5 * 3600
    assert html_to_text("<div>a</div><div>b</div>") == "a\nb"
