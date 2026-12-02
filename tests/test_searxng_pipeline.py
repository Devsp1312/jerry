"""End to end: pipeline -> SearxngWarrantyLookup -> fake SearXNG HTTP server."""

from __future__ import annotations

from dataclasses import replace

import pytest

from jerry import inbox, repository as repo
from jerry.pipeline import Pipeline
from jerry.searxng import SearxngWarrantyLookup

from .conftest import SUBMITTED_AT
from .fake_searxng import FakeSearxng
from .test_searxng import REVIEW_PAGE, SONY_PAGE
from .test_pipeline import tv_json


@pytest.fixture
def server():
    with FakeSearxng() as fake:
        yield fake


@pytest.fixture
def web_settings(settings, server):
    return replace(settings, web_lookup_enabled=True, searxng_url=server.url)


def ingest(web_settings, conn, llm):
    llm.json_responses.append(tv_json())
    return Pipeline(web_settings, llm).ingest_text(conn, "tv", SUBMITTED_AT)


def warranty_questions(conn, record_id):
    return [q for q in repo.get_questions(conn, record_id) if q["field_path"] == "warranty_months"]


def test_pipeline_builds_the_searxng_backend_from_settings(web_settings, llm):
    assert isinstance(Pipeline(web_settings, llm)._lookup, SearxngWarrantyLookup)


def test_found_warranty_is_stored_unverified_with_source(web_settings, server, conn, llm):
    server.set_results([SONY_PAGE])
    result = ingest(web_settings, conn, llm)

    warranty = repo.get_warranties(conn, result.record_id)[0]
    assert warranty["duration_months"] == 12 and warranty["source"] == "web_lookup"
    assert warranty["source_url"] == SONY_PAGE["url"] and warranty["verified"] is False
    assert warranty["end_date"] == "2027-11-20"
    assert warranty_questions(conn, result.record_id) == []


def test_only_the_allowlisted_query_reaches_searxng_and_is_logged(web_settings, server, conn, llm):
    server.set_results([SONY_PAGE])
    ingest(web_settings, conn, llm)

    assert len(server.requests) == 1
    method, path, params = server.requests[0]
    assert (method, path) == ("GET", "/search")
    sent = params["q"][0]
    assert sent == "Sony X80K 55 inch 4K TV warranty length"
    for private in ("Best Buy", "499", "BBY01", "4242", "2026", "Dev"):
        assert private not in repr(server.requests)
    logged = conn.execute("SELECT query, outcome FROM egress_log").fetchall()
    assert [(r["query"], r["outcome"]) for r in logged] == [(sent, "found")]


def test_nothing_found_creates_inbox_question_instead_of_guessing(web_settings, server, conn, llm):
    result = ingest(web_settings, conn, llm)

    assert repo.get_warranties(conn, result.record_id) == []
    questions = warranty_questions(conn, result.record_id)
    assert len(questions) == 1 and questions[0]["status"] == "open"
    assert questions[0]["item_id"] is not None and questions[0]["suggested_value"] is None
    assert conn.execute("SELECT outcome FROM egress_log").fetchone()[0] == "not_found"


def test_low_confidence_hint_is_only_a_suggestion(web_settings, server, conn, llm):
    server.set_results(
        [{"url": "https://blog.example.org/tv", "title": "Sony TVs",
          "content": "Sony offers a 2 year warranty on select models"}]
    )
    result = ingest(web_settings, conn, llm)

    assert repo.get_warranties(conn, result.record_id) == []
    question = warranty_questions(conn, result.record_id)[0]
    assert question["suggested_value"] == "24"
    assert "https://blog.example.org/tv" in question["prompt"]


def test_medium_confidence_is_stored_unverified(web_settings, server, conn, llm):
    server.set_results([REVIEW_PAGE])
    result = ingest(web_settings, conn, llm)
    warranty = repo.get_warranties(conn, result.record_id)[0]
    assert warranty["source_url"] == REVIEW_PAGE["url"] and warranty["verified"] is False


def test_searxng_outage_does_not_break_ingestion_or_spam_questions(web_settings, server, conn, llm):
    server.status = 500
    result = ingest(web_settings, conn, llm)

    assert result.status == "stored"
    assert warranty_questions(conn, result.record_id) == []
    assert conn.execute("SELECT outcome FROM egress_log").fetchone()[0] == "error"


def test_unset_url_keeps_lookup_off(settings, server, conn, llm):
    result = ingest(settings, conn, llm)
    assert server.requests == []
    assert conn.execute("SELECT COUNT(*) FROM egress_log").fetchone()[0] == 0
    assert warranty_questions(conn, result.record_id) == []


def test_non_durable_purchases_are_not_looked_up(web_settings, server, conn, llm):
    llm.json_responses.append(tv_json() | {"category": "groceries"})
    Pipeline(web_settings, llm).ingest_text(conn, "x", SUBMITTED_AT)
    assert server.requests == []


def test_answering_the_warranty_question_records_a_verified_user_warranty(
    web_settings, conn, llm, settings
):
    result = ingest(web_settings, conn, llm)
    question = warranty_questions(conn, result.record_id)[0]

    bundle = inbox.answer_question(conn, question["id"], "2 years", settings.tz)

    warranty = bundle["warranties"][0]
    assert (warranty["duration_months"], warranty["source"], warranty["verified"]) == (24, "user", True)
    assert warranty["end_date"] == "2028-11-20"
    assert any(e["event_type"] == "warranty_expiry" for e in bundle["events"])


def test_answering_a_low_confidence_question_replaces_nothing_else(web_settings, server, conn, llm, settings):
    server.set_results(
        [{"url": "https://blog.example.org/tv", "title": "Sony TVs",
          "content": "Sony offers a 2 year warranty on select models"}]
    )
    result = ingest(web_settings, conn, llm)
    question = warranty_questions(conn, result.record_id)[0]
    bundle = inbox.answer_question(conn, question["id"], question["suggested_value"], settings.tz)
    assert [w["duration_months"] for w in bundle["warranties"]] == [24]


@pytest.mark.parametrize("answer", ["soon", "lifetime", "0", "5000 years"])
def test_unparseable_warranty_answers_are_rejected(web_settings, conn, llm, settings, answer):
    result = ingest(web_settings, conn, llm)
    question = warranty_questions(conn, result.record_id)[0]
    with pytest.raises(inbox.InboxValidation):
        inbox.answer_question(conn, question["id"], answer, settings.tz)
    assert repo.get_warranties(conn, result.record_id) == []
