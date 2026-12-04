from __future__ import annotations

from dataclasses import replace

import pytest

from jerry import repository as repo
from jerry.config import Settings
from jerry.enrichment import WarrantyLookupResult, build_warranty_query
from jerry.extraction import ExtractionError, Extractor, parse_money
from jerry.inbox import (
    InboxConflict,
    InboxValidation,
    answer_question,
    dismiss_question,
)
from jerry.llm import LLMUnavailable, MockLLMClient, parse_json_object
from jerry.pipeline import Pipeline
from tests.conftest import SUBMITTED_AT, oil_change_json


def make_pipeline(settings, llm, lookup=None):
    return Pipeline(settings, llm, lookup)


def test_oil_change_yesterday_resolves_relative_date_and_stores_record(settings, conn, llm):
    llm.json_responses.append(oil_change_json())
    result = make_pipeline(settings, llm).ingest_text(
        conn, "oil change yesterday at Jiffy Lube $89", SUBMITTED_AT
    )
    assert result.status == "stored"
    record = repo.get_record(conn, result.record_id)
    assert record["occurred_date"] == "2026-11-30"
    assert record["merchant"] == "Jiffy Lube"
    assert record["total"] == 89.0
    assert record["source_type"] == "text"
    assert repo.get_questions(conn, result.record_id) == []


def test_model_computed_date_is_overridden_by_deterministic_resolution(settings, conn, llm):
    llm.json_responses.append(oil_change_json(occurred_date="2020-01-01"))
    result = make_pipeline(settings, llm).ingest_text(conn, "oil change yesterday $89", SUBMITTED_AT)
    assert repo.get_record(conn, result.record_id)["occurred_date"] == "2026-11-30"


def test_prompt_contains_submission_time_but_never_card_numbers(settings, conn, llm):
    llm.json_responses.append(oil_change_json(occurred_date_text=None, occurred_date="2026-11-30"))
    make_pipeline(settings, llm).ingest_text(
        conn, "Jiffy Lube $89 paid 4111 1111 1111 1111 cvv 123", SUBMITTED_AT
    )
    _, system, user = llm.calls[0]
    assert "2026-12-01 21:52" in user and "Tuesday" in user
    assert "4111" not in user and "123" not in user.replace("2026", "")
    assert "[CARD ending 1111]" in user


def test_card_last4_comes_from_gate_when_model_omits_it(settings, conn, llm):
    llm.json_responses.append(oil_change_json())
    result = make_pipeline(settings, llm).ingest_text(
        conn, "Jiffy Lube $89 card 4111 1111 1111 1111", SUBMITTED_AT
    )
    record = repo.get_record(conn, result.record_id)
    assert record["payment_last4"] == "1111"
    assert record["payment_network"] == "visa"


def test_excluded_document_is_skipped_without_calling_the_model(settings, conn, llm):
    result = make_pipeline(settings, llm).ingest_text(
        conn, "Bank statement account number: 123456789012", SUBMITTED_AT
    )
    assert result.status == "skipped_excluded"
    assert result.note == "Skipped excluded document"
    assert llm.calls == []
    assert conn.execute("SELECT COUNT(*) FROM records").fetchone()[0] == 0


def test_model_output_containing_a_card_number_is_masked_before_storage(settings, conn, llm):
    llm.json_responses.append(
        oil_change_json(items=[{"name": "Oil change", "notes": "paid 4111111111111111"}])
    )
    result = make_pipeline(settings, llm).ingest_text(conn, "oil change yesterday $89", SUBMITTED_AT)
    notes = repo.get_items(conn, result.record_id)[0]["notes"]
    assert "4111111111111111" not in notes
    assert "[CARD ending 1111]" in notes


def test_model_output_containing_excluded_data_is_not_stored(settings, conn, llm):
    llm.json_responses.append(oil_change_json(extra={"note": "SSN 123-45-6789"}))
    result = make_pipeline(settings, llm).ingest_text(conn, "oil change yesterday $89", SUBMITTED_AT)
    assert result.status == "skipped_excluded"
    assert conn.execute("SELECT COUNT(*) FROM records").fetchone()[0] == 0


def test_missing_fields_create_inbox_questions(settings, conn, llm):
    llm.json_responses.append({"merchant": None, "total": None, "confidence": 0.9,
                               "items": [{"name": "Sunglasses"}]})
    result = make_pipeline(settings, llm).ingest_text(conn, "bought sunglasses", SUBMITTED_AT)
    questions = repo.get_questions(conn, result.record_id)
    assert {q["field_path"] for q in questions} == {"merchant", "occurred_date", "total"}
    assert all(q["status"] == "open" for q in questions)
    total_q = next(q for q in questions if q["field_path"] == "total")
    assert total_q["prompt"] == "How much was the Sunglasses purchase?"


def test_unresolved_relative_date_is_quoted_in_the_question(settings, conn, llm):
    llm.json_responses.append(oil_change_json(occurred_date_text="last week"))
    result = make_pipeline(settings, llm).ingest_text(conn, "oil change last week", SUBMITTED_AT)
    question = repo.get_questions(conn, result.record_id)[0]
    assert question["field_path"] == "occurred_date"
    assert '"last week"' in question["prompt"]
    assert "date_text_unresolved" in result.warnings


def test_low_confidence_creates_confirmation_questions_with_suggestions(settings, conn, llm):
    llm.json_responses.append(oil_change_json(confidence=0.3))
    result = make_pipeline(settings, llm).ingest_text(conn, "oil change yesterday $89", SUBMITTED_AT)
    questions = {q["field_path"]: q for q in repo.get_questions(conn, result.record_id)}
    assert set(questions) == {"merchant", "occurred_date", "total"}
    assert questions["total"]["suggested_value"] == "89.0"
    assert questions["occurred_date"]["suggested_value"] == "2026-11-30"


def test_future_purchase_date_is_rejected_and_asked_about(settings, conn, llm):
    llm.json_responses.append(
        oil_change_json(occurred_date="2027-05-01", occurred_date_text=None)
    )
    result = make_pipeline(settings, llm).ingest_text(conn, "oil change $89", SUBMITTED_AT)
    assert repo.get_record(conn, result.record_id)["occurred_date"] is None
    assert "implausible_date" in result.warnings
    assert [q["field_path"] for q in repo.get_questions(conn, result.record_id)] == ["occurred_date"]


def test_answering_a_question_updates_record_recomputes_warranty_and_closes_it(settings, conn, llm):
    llm.json_responses.append(
        {
            "merchant": "Ray-Ban Store",
            "total": 150,
            "confidence": 0.9,
            "category": "clothing",
            "items": [{"name": "Sunglasses", "brand": "Ray-Ban", "warranty_months": 24}],
        }
    )
    result = make_pipeline(settings, llm).ingest_text(conn, "bought sunglasses", SUBMITTED_AT)
    warranty = repo.get_warranties(conn, result.record_id)[0]
    assert warranty["end_date"] is None
    assert repo.get_events(conn, result.record_id) == []

    question = repo.get_questions(conn, result.record_id)[0]
    assert question["field_path"] == "occurred_date"
    bundle = answer_question(conn, question["id"], "2026-06-15", settings.tz)

    assert bundle["record"]["occurred_date"] == "2026-06-15"
    assert bundle["warranties"][0]["start_date"] == "2026-06-15"
    assert bundle["warranties"][0]["end_date"] == "2028-06-15"
    assert [e["event_type"] for e in bundle["events"]] == ["warranty_expiry"]
    assert bundle["events"][0]["sync_state"] == "pending_write"
    assert bundle["inbox_questions"][0]["status"] == "answered"
    with pytest.raises(InboxConflict):
        answer_question(conn, question["id"], "2026-06-16", settings.tz)


def test_relative_answers_resolve_against_original_submission_time(settings, conn, llm):
    llm.json_responses.append({"merchant": "Wawa", "total": 5, "confidence": 0.9})
    result = make_pipeline(settings, llm).ingest_text(conn, "Wawa $5", SUBMITTED_AT)
    question = repo.get_questions(conn, result.record_id)[0]
    answer_question(conn, question["id"], "last Friday", settings.tz)
    assert repo.get_record(conn, result.record_id)["occurred_date"] == "2026-11-27"


@pytest.mark.parametrize(
    "field_value",
    [("total", "free"), ("total", "-5"), ("occurred_date", "someday"), ("occurred_date", "2099-01-01"),
     ("merchant", "4111 1111 1111 1111")],
)
def test_invalid_answers_are_rejected_and_leave_question_open(settings, conn, llm, field_value):
    field, value = field_value
    llm.json_responses.append({"confidence": 0.9, "items": [{"name": "Thing"}]})
    result = make_pipeline(settings, llm).ingest_text(conn, "thing", SUBMITTED_AT)
    question = next(q for q in repo.get_questions(conn, result.record_id) if q["field_path"] == field)
    with pytest.raises(InboxValidation):
        answer_question(conn, question["id"], value, settings.tz)
    assert conn.execute(
        "SELECT status FROM inbox_questions WHERE id = ?", (question["id"],)
    ).fetchone()[0] == "open"


def test_dismiss(settings, conn, llm):
    llm.json_responses.append({"confidence": 0.9, "items": [{"name": "Thing"}]})
    result = make_pipeline(settings, llm).ingest_text(conn, "thing", SUBMITTED_AT)
    questions = repo.get_questions(conn, result.record_id)
    for question in questions:
        dismiss_question(conn, question["id"])
    assert repo.pending_open_questions(conn) == []
    assert len(repo.pending_open_questions(conn, "dismissed")) == len(questions)
    with pytest.raises(InboxConflict):
        dismiss_question(conn, questions[0]["id"])


def test_output_with_no_facts_is_nothing_to_record_not_an_error(settings, conn):
    llm = MockLLMClient(json_responses=[{"confidence": 0.9}, {}])
    result = make_pipeline(settings, llm).ingest_text(conn, "blorp zzz flarn", SUBMITTED_AT)
    assert result.status == "nothing_to_record"
    assert "nothing was saved" in result.note
    assert len(llm.calls) == 2
    assert conn.execute("SELECT COUNT(*) FROM records").fetchone()[0] == 0


def test_invalid_model_json_is_retried_then_fails_without_storing(settings, conn):
    llm = MockLLMClient(json_responses=["not json at all", "{\"items\": \"nope\", \"total\": [1]}"])
    with pytest.raises(ExtractionError):
        Extractor(llm).extract("x", SUBMITTED_AT, settings.tz)
    assert len(llm.calls) == 2


def test_unavailable_model_propagates(settings, conn):
    llm = MockLLMClient(json_responses=[LLMUnavailable("down")])
    with pytest.raises(LLMUnavailable):
        make_pipeline(settings, llm).ingest_text(conn, "x", SUBMITTED_AT)
    assert len(llm.calls) == 1
    assert conn.execute("SELECT COUNT(*) FROM records").fetchone()[0] == 0


def test_delivery_and_return_deadline_create_pending_calendar_events(settings, conn, llm):
    llm.json_responses.append(
        oil_change_json(
            merchant="Amazon",
            occurred_date_text=None,
            occurred_date="2026-11-28",
            delivery_eta="Friday",
            return_deadline="2026-12-28",
        )
    )
    result = make_pipeline(settings, llm).ingest_text(conn, "order", SUBMITTED_AT)
    events = {e["event_type"]: e for e in repo.get_events(conn, result.record_id)}
    assert events["delivery"]["start_at"] == "2026-12-04"
    assert events["return_deadline"]["start_at"] == "2026-12-28"
    assert all(e["all_day"] and e["sync_state"] == "pending_write" for e in events.values())


def test_synced_events_survive_regeneration(settings, conn, llm):
    llm.json_responses.append(oil_change_json(return_deadline="2026-12-28", occurred_date_text=None,
                                              occurred_date="2026-11-28"))
    result = make_pipeline(settings, llm).ingest_text(conn, "order", SUBMITTED_AT)
    conn.execute("UPDATE events SET sync_state='synced', calendar_event_id='EK1'")
    conn.commit()
    repo.sync_events(conn, result.record_id)
    events = repo.get_events(conn, result.record_id)
    assert len(events) == 1 and events[0]["calendar_event_id"] == "EK1"


class FakeLookup:
    def __init__(self, result=WarrantyLookupResult(12, "https://example.com/warranty")):
        self.queries: list[str] = []
        self.result = result

    def lookup(self, query):
        self.queries.append(query)
        return self.result


def tv_json():
    return {
        "merchant": "Best Buy",
        "category": "electronics",
        "occurred_date": "2026-11-20",
        "total": 499.99,
        "order_number": "BBY01-806123456",
        "payment_last4": "4242",
        "confidence": 0.95,
        "items": [{"name": "55 inch 4K TV", "brand": "Sony", "model": "X80K"}],
    }


def test_web_lookup_sends_only_scrubbed_query_and_stores_unverified_warranty(settings, conn, llm):
    settings = replace(settings, web_lookup_enabled=True)
    lookup = FakeLookup()
    llm.json_responses.append(tv_json())
    result = make_pipeline(settings, llm, lookup).ingest_text(conn, "tv", SUBMITTED_AT)

    assert lookup.queries == ["Sony X80K 55 inch 4K TV warranty length"]
    for secret in ("Best Buy", "499", "BBY01", "4242", "2026"):
        assert secret not in lookup.queries[0]
    warranty = repo.get_warranties(conn, result.record_id)[0]
    assert warranty["source"] == "web_lookup"
    assert warranty["source_url"] == "https://example.com/warranty"
    assert warranty["verified"] is False
    assert (warranty["start_date"], warranty["end_date"]) == ("2026-11-20", "2027-11-20")
    log = conn.execute("SELECT query, outcome FROM egress_log").fetchall()
    assert [(r["query"], r["outcome"]) for r in log] == [(lookup.queries[0], "found")]
    assert any(e["event_type"] == "warranty_expiry" for e in repo.get_events(conn, result.record_id))


def test_web_lookup_disabled_by_default_makes_no_calls(settings, conn, llm):
    lookup = FakeLookup()
    llm.json_responses.append(tv_json())
    make_pipeline(settings, llm, lookup).ingest_text(conn, "tv", SUBMITTED_AT)
    assert lookup.queries == []
    assert conn.execute("SELECT COUNT(*) FROM egress_log").fetchone()[0] == 0


def test_web_lookup_skips_non_durable_and_items_with_receipt_warranty(settings, conn, llm):
    settings = replace(settings, web_lookup_enabled=True)
    lookup = FakeLookup()
    groceries = tv_json() | {"category": "groceries"}
    llm.json_responses.append(groceries)
    make_pipeline(settings, llm, lookup).ingest_text(conn, "x", SUBMITTED_AT)
    covered = tv_json()
    covered["items"][0]["warranty_months"] = 24
    llm.json_responses.append(covered)
    make_pipeline(settings, llm, lookup).ingest_text(conn, "y", SUBMITTED_AT)
    assert lookup.queries == []


def test_web_lookup_failure_does_not_break_ingestion(settings, conn, llm):
    class Boom:
        def lookup(self, query):
            raise RuntimeError("network down")

    settings = replace(settings, web_lookup_enabled=True)
    llm.json_responses.append(tv_json())
    result = make_pipeline(settings, llm, Boom()).ingest_text(conn, "tv", SUBMITTED_AT)
    assert result.status == "stored"
    assert conn.execute("SELECT outcome FROM egress_log").fetchone()[0] == "error"


@pytest.mark.parametrize(
    "brand,model,product,expected",
    [
        ("Sony", "X80K", "TV", "Sony X80K TV warranty length"),
        ("Sony", None, "Headphones", "Sony Headphones warranty length"),
        ("Sony", "WH-1000XM5", "WH-1000XM5", "Sony WH-1000XM5 warranty length"),
        (None, "X80K", "TV", None),
        ("Sony", None, None, None),
        ("Sony", "123456789012", "TV", "Sony TV warranty length"),
        ("jane@example.com", "X", "TV", None),
    ],
)
def test_warranty_query_allowlist(brand, model, product, expected):
    assert build_warranty_query(brand, model, product) == expected


def test_search_index_updates_when_record_changes(settings, conn, llm):
    from jerry.search import search_records

    llm.json_responses.append({"merchant": "Wawa", "total": 5, "confidence": 0.9})
    result = make_pipeline(settings, llm).ingest_text(conn, "Wawa $5", SUBMITTED_AT)
    assert [r["id"] for r in search_records(conn, "wawa")] == [result.record_id]
    repo.update_record_fields(conn, result.record_id, {"merchant": "Sheetz"})
    repo.reindex_record(conn, result.record_id)
    assert search_records(conn, "wawa") == []
    assert [r["id"] for r in search_records(conn, "sheetz")] == [result.record_id]


def test_parse_helpers():
    assert parse_money("$1,234.50") == 1234.5
    assert parse_money("12,50") == 12.5
    assert parse_money("abc") is None
    assert parse_json_object("```json\n{\"a\": 1}\n```") == {"a": 1}
    assert parse_json_object("Sure! {\"a\": 1} done") == {"a": 1}
    assert Settings.from_env({"JERRY_CONFIDENCE_THRESHOLD": "0.8"}).confidence_threshold == 0.8
