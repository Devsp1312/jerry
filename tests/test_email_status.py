from __future__ import annotations

import imaplib
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from jerry import email_worker
from jerry.api import create_app
from jerry.email_worker import (
    STATUS_KEY,
    WorkerStats,
    check_connection,
    error_kind,
    is_configured,
    read_status,
    run_loop,
    write_status,
)
from jerry.config import ConfigError
from jerry.llm import MockLLMClient
from tests.conftest import AUTH, oil_change_json
from tests.test_email_worker import FakeMailbox, build_email

SECRET = "super-secret-app-password"


@pytest.fixture
def configured(settings):
    return replace(
        settings, imap_host="imap.example.com", imap_user="jerry@example.com", imap_password=SECRET
    )


def test_status_before_any_worker_run(client):
    data = client.get("/v1/email/status", headers=AUTH).json()
    assert data["state"] == "not_running" and data["configured"] is False
    assert data["stale"] is True and data["mailbox"] is None


def test_status_requires_auth(client):
    assert client.get("/v1/email/status").status_code == 401


def test_unconfigured_worker_reports_not_configured_and_does_not_crash(settings, monkeypatch):
    monkeypatch.setattr(email_worker, "OllamaClient", lambda s: MockLLMClient())
    run_loop(settings, once=True)
    client = TestClient(create_app(settings, MockLLMClient()))
    data = client.get("/v1/email/status", headers=AUTH).json()
    assert (data["state"], data["configured"], data["stale"]) == ("not_configured", False, False)


def test_ok_status_accumulates_counts_without_secrets(configured, conn):
    write_status(conn, configured, "ok", WorkerStats(seen=3, ingested=2, duplicates=1))
    write_status(conn, configured, "ok", WorkerStats(seen=4, ingested=1, duplicates=3))
    status = read_status(conn)
    assert status["state"] == "ok" and status["mailbox"] == "jerry@example.com"
    assert status["last_stats"]["seen"] == 4
    assert status["totals"]["ingested"] == 3 and status["totals"]["seen"] == 7
    raw = conn.execute("SELECT value FROM meta WHERE key = ?", (STATUS_KEY,)).fetchone()[0]
    assert SECRET not in raw


def test_error_status_keeps_last_good_time(configured, conn):
    write_status(conn, configured, "ok", WorkerStats(seen=1))
    ok_at = read_status(conn)["last_ok_at"]
    write_status(conn, configured, "error", error="login_failed")
    status = read_status(conn)
    assert (status["state"], status["last_error"], status["last_ok_at"]) == ("error", "login_failed", ok_at)


def test_api_reports_status_and_marks_old_status_stale(configured, conn):
    client = TestClient(create_app(configured, MockLLMClient()))
    write_status(conn, configured, "ok", WorkerStats(seen=2, ingested=1))
    data = client.get("/v1/email/status", headers=AUTH).json()
    assert (data["state"], data["stale"], data["mailbox"]) == ("ok", False, "jerry@example.com")
    assert SECRET not in client.get("/v1/email/status", headers=AUTH).text
    with conn:
        conn.execute(
            "UPDATE meta SET value = json_set(value, '$.updated_at', '2020-01-01T00:00:00+00:00') WHERE key = ?",
            (STATUS_KEY,),
        )
    data = client.get("/v1/email/status", headers=AUTH).json()
    assert (data["state"], data["stale"]) == ("not_running", True)


def test_worker_polls_through_the_pipeline_and_logs_email_submission(configured, conn, monkeypatch):
    llm = MockLLMClient()
    llm.json_responses.append(oil_change_json())
    mailbox = FakeMailbox({"1": build_email("<m1@x>", "Jiffy Lube oil change. Total $89")})
    monkeypatch.setattr(email_worker, "OllamaClient", lambda s: llm)
    monkeypatch.setattr(email_worker, "ImapMailbox", lambda s: mailbox)
    run_loop(configured, once=True)
    assert read_status(conn)["totals"]["ingested"] == 1
    row = conn.execute("SELECT source_type, status FROM submissions").fetchone()
    assert (row["source_type"], row["status"]) == ("email", "stored")


def test_imap_failure_is_reported_as_a_kind_only(configured, conn, monkeypatch):
    def boom(settings):
        raise imaplib.IMAP4.error(f"[AUTHENTICATIONFAILED] Invalid credentials for {SECRET}")

    monkeypatch.setattr(email_worker, "OllamaClient", lambda s: MockLLMClient())
    monkeypatch.setattr(email_worker, "ImapMailbox", boom)
    run_loop(configured, once=True)
    status = read_status(conn)
    assert (status["state"], status["last_error"]) == ("error", "login_failed")
    assert SECRET not in str(status)


@pytest.mark.parametrize(
    "exc,kind",
    [
        (imaplib.IMAP4.error("AUTHENTICATIONFAILED"), "login_failed"),
        (imaplib.IMAP4.error("weird"), "imap_error"),
        (ConnectionRefusedError(), "network"),
        (TimeoutError(), "network"),
        (ConfigError("IMAP folder 'X' could not be opened"), "folder_missing"),
        (ValueError(), "internal_error"),
    ],
)
def test_error_kind(exc, kind):
    assert error_kind(exc) == kind


def test_check_reports_unconfigured(settings, capsys):
    assert is_configured(settings) is False
    assert check_connection(settings) == 2
    assert "not configured" in capsys.readouterr().out


def test_check_success_and_failure_print_no_password(configured, capsys):
    box = FakeMailbox({"1": build_email("<a@x>"), "2": build_email("<b@x>")})
    assert check_connection(configured, lambda: box) == 0
    out = capsys.readouterr().out
    assert "2 message(s)" in out and SECRET not in out and box.closed

    def bad():
        raise imaplib.IMAP4.error(f"AUTHENTICATIONFAILED {SECRET}")

    assert check_connection(configured, bad) == 1
    out = capsys.readouterr().out
    assert "login_failed" in out and SECRET not in out
