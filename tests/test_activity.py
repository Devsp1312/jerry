from __future__ import annotations

import sqlite3
from dataclasses import replace

from fastapi.testclient import TestClient

from jerry.api import create_app
from jerry.db import connect, init_db, migrate
from jerry.llm import LLMUnavailable, MockLLMClient
from tests.conftest import AUTH, SUBMITTED_AT, oil_change_json

SUBMIT_AT = SUBMITTED_AT.isoformat()
FAKE_RECEIPT = (
    "FAKE TEST MART #0001\nDate: 11/28/2026\nWidget (fake) 1 x $12.00\nTotal $12.00\n"
    "Order TEST-ORDER-123"
)


def post(client, text, **extra):
    return client.post("/v1/submit", json={"text": text, "submitted_at": SUBMIT_AT, **extra}, headers=AUTH)


def activity(client, **params):
    response = client.get("/v1/activity", params=params, headers=AUTH)
    assert response.status_code == 200
    return response.json()


def test_activity_requires_auth(client):
    assert client.get("/v1/activity").status_code == 401
    assert client.get("/v1/activity", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_empty_activity(client):
    assert activity(client) == {"total": 0, "latest_id": 0, "offset": 0, "items": []}


def test_every_outcome_is_listed_newest_first(settings, llm):
    client = TestClient(create_app(settings, llm))
    llm.json_responses.append(oil_change_json())
    assert post(client, FAKE_RECEIPT).status_code == 200
    assert post(client, "hi").json()["status"] == "nothing_to_record"
    assert post(client, "when does my warranty end?").json()["status"] == "question"
    llm.json_responses.append(LLMUnavailable("down"))
    assert post(client, FAKE_RECEIPT).status_code == 503
    llm.json_responses.extend(["nope", "nope"])
    assert post(client, FAKE_RECEIPT, source_type="upload").status_code == 422

    data = activity(client)
    assert data["total"] == 5 and data["latest_id"] == 5
    statuses = [(i["status"], i["source_type"], i["error_kind"]) for i in data["items"]]
    assert statuses == [
        ("error", "upload", "extraction_failed"),
        ("error", "text", "model_unavailable"),
        ("question", "text", None),
        ("nothing_to_record", "text", None),
        ("stored", "text", None),
    ]
    stored = data["items"][-1]
    assert stored["record"]["record"]["merchant"] == "Jiffy Lube"
    assert stored["record"]["items"][0]["name"] == "Oil change"
    assert stored["record_id"] == stored["record"]["record"]["id"]
    assert all(i["record"] is None for i in data["items"][:-1])


def test_paging(settings, llm):
    client = TestClient(create_app(settings, llm))
    for _ in range(3):
        post(client, "hi")
    page = activity(client, limit=2, offset=1)
    assert page["total"] == 3 and [i["id"] for i in page["items"]] == [2, 1]
    assert client.get("/v1/activity", params={"limit": 0}, headers=AUTH).status_code == 422


def test_no_submitted_text_is_ever_stored(settings, llm, conn):
    client = TestClient(create_app(settings, llm))
    llm.json_responses.append(oil_change_json())
    post(client, FAKE_RECEIPT)
    llm.json_responses.extend(["nope", "nope"])
    post(client, FAKE_RECEIPT + " extra words that fail extraction")
    post(client, "hi")
    body = client.get("/v1/activity", headers=AUTH).text
    for fragment in ("FAKE TEST MART", "Widget (fake)", "TEST-ORDER-123", "extra words"):
        assert fragment not in body
    dump = "\n".join(str(tuple(r)) for r in conn.execute("SELECT * FROM submissions"))
    assert "FAKE TEST MART" not in dump and "TEST-ORDER-123" not in dump


def test_preview_is_only_for_greetings_and_questions(settings, llm, conn):
    client = TestClient(create_app(settings, llm))
    llm.json_responses.append(oil_change_json())
    post(client, FAKE_RECEIPT)
    post(client, "hi")
    post(client, "what did I buy at Target last week?")
    rows = {r["status"]: r["preview"] for r in conn.execute("SELECT status, preview FROM submissions")}
    assert rows["stored"] is None
    assert rows["nothing_to_record"] == "hi"
    assert rows["question"] == "what did I buy at Target last week?"


def test_card_numbers_never_reach_the_preview(settings, llm, conn):
    client = TestClient(create_app(settings, llm))
    response = post(client, "what about my card 4111 1111 1111 1111?")
    assert response.status_code == 200
    dump = "\n".join(str(tuple(r)) for r in conn.execute("SELECT * FROM submissions"))
    assert "4111" not in dump and "1111 1111" not in dump
    assert "4111" not in client.get("/v1/activity", headers=AUTH).text


def test_long_preview_is_truncated(settings, llm, conn):
    client = TestClient(create_app(settings, llm))
    post(client, "what " + "did i buy " * 20 + "?")
    assert len(conn.execute("SELECT preview FROM submissions").fetchone()[0]) <= 120


def test_unknown_source_type_logs_nothing(settings, llm, conn):
    client = TestClient(create_app(settings, llm))
    assert post(client, "hi", source_type="bogus").status_code == 422
    assert conn.execute("SELECT COUNT(*) FROM submissions").fetchone()[0] == 0


def test_migration_backfills_existing_records(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    from jerry.db import _migration_files

    version, name, sql = _migration_files()[0]
    conn.executescript(
        "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL);"
        + sql
        + f"INSERT INTO schema_migrations VALUES ({version}, '{name}', 'x');"
    )
    conn.execute(
        "INSERT INTO records (source_type, merchant, submitted_at, created_at, updated_at) "
        "VALUES ('email', 'Fake Old Shop', '2026-11-01T10:00:00+00:00', 'c', 'u')"
    )
    conn.execute(
        "INSERT INTO records (source_type, merchant, submitted_at, created_at, updated_at, deleted_at) "
        "VALUES ('text', 'Fake Deleted', '2026-11-02T10:00:00+00:00', 'c', 'u', 'd')"
    )
    conn.commit()
    assert migrate(conn) == [2]
    rows = [dict(r) for r in conn.execute("SELECT * FROM submissions")]
    assert len(rows) == 1
    assert (rows[0]["status"], rows[0]["source_type"], rows[0]["record_id"]) == ("stored", "email", 1)
    assert rows[0]["note"] is None and rows[0]["preview"] is None


def test_logging_failure_does_not_break_submit(settings, llm, monkeypatch):
    from jerry import repository

    def boom(*args, **kwargs):
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(repository, "insert_submission", boom)
    client = TestClient(create_app(settings, llm))
    assert post(client, "hi").status_code == 200


def test_connection_can_be_closed_from_another_thread(settings):
    import threading

    init_db(settings.db_path)
    conn = connect(settings.db_path)
    errors: list[Exception] = []

    def use_and_close():
        try:
            conn.execute("SELECT 1").fetchone()
            conn.close()
        except Exception as exc:  # pragma: no cover - the failure being guarded against
            errors.append(exc)

    thread = threading.Thread(target=use_and_close)
    thread.start()
    thread.join()
    assert errors == []


def test_concurrent_reads_all_succeed(client):
    from concurrent.futures import ThreadPoolExecutor

    paths = ["/v1/activity", "/v1/inbox?status=open", "/v1/events?state=pending_write"] * 12
    with ThreadPoolExecutor(max_workers=12) as pool:
        codes = list(pool.map(lambda p: client.get(p, headers=AUTH).status_code, paths))
    assert set(codes) == {200}
