from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from jerry import repository as repo
from jerry.api import create_app
from jerry.extraction import ExtractionError, Extractor, NothingToRecord, STRICT_RETRY_SUFFIX
from jerry.intent import classify
from jerry.llm import MockLLMClient
from jerry.pipeline import Pipeline

from .conftest import AUTH, SUBMITTED_AT, oil_change_json

GREETINGS = [
    "hi", "Hi!", "hello", "Hello there", "hey", "HEY!!", "yo", "good morning", "Good evening, Jerry",
    "thanks", "thank you!", "ok", "okay", "cool", "test", "testing", "bye", "how are you",
    "what's up", "who are you", "what can you do", "help", "hi.", "  hi  ", "👋", "?", "...",
]

QUESTIONS = [
    "when does my headphone warranty end?",
    "what did I spend at Target?",
    "how much was the oil change",
    "Did I buy anything at Best Buy last month?",
    "show me my receipts from November",
    "which warranties expire soon",
    "do my headphones still have warranty",
]

RECORDS = [
    "oil change yesterday",
    "coffee",
    "bought some headphones last week",
    "Did oil change at Jiffy Lube $89",
    "Target 11/28 milk $3.49 eggs $4.19 total $7.68",
    "Returned the shoes to Zappos, refund $60",
    "What a day. Starbucks latte $5.75 this morning",
    "Order #123 shipped\nAnker charger $25.99\nTotal $25.99",
]


@pytest.mark.parametrize("text", GREETINGS)
def test_greetings_and_small_talk_are_not_records(text):
    assert classify(text).kind in {"greeting", "empty"}


@pytest.mark.parametrize("text", QUESTIONS)
def test_questions_are_routed_away_from_extraction(text):
    assert classify(text).kind == "question"


@pytest.mark.parametrize("text", RECORDS)
def test_real_notes_still_go_to_the_extractor(text):
    assert classify(text).kind == "record"


@pytest.mark.parametrize("text", ["hi", "hello there", "thanks!", "good morning", "?"])
def test_submit_greeting_is_friendly_200_with_no_model_call_and_no_record(settings, text):
    llm = MockLLMClient()
    client = TestClient(create_app(settings, llm))
    response = client.post("/v1/submit", json={"text": text}, headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "nothing_to_record"
    assert "Send me a receipt" in body["note"]
    assert body["record"] is None and body["record_id"] is None
    assert llm.calls == []
    assert body["answer"] is None


def test_submit_question_is_answered_from_stored_facts_and_stores_nothing(settings, conn):
    llm = MockLLMClient(
        json_responses=[],
        text_responses=["You have no matching records."],
    )
    client = TestClient(create_app(settings, llm))
    response = client.post(
        "/v1/submit", json={"text": "when does my headphone warranty end?"}, headers=AUTH
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "question"
    assert "nothing was saved" in body["note"]
    assert body["record_id"] is None
    assert conn.execute("SELECT COUNT(*) FROM records").fetchone()[0] == 0


def test_submit_question_with_no_stored_facts_gets_a_plain_answer(settings):
    client = TestClient(create_app(settings, MockLLMClient()))
    body = client.post("/v1/submit", json={"text": "what did I spend at Target?"}, headers=AUTH).json()
    assert body["status"] == "question"
    assert isinstance(body["answer"], str) and body["answer"]
    assert body["record_id"] is None


def test_unreadable_model_output_is_a_friendly_422(settings):
    client = TestClient(create_app(settings, MockLLMClient(json_responses=["nope", "nope"])))
    response = client.post("/v1/submit", json={"text": "Bought stuff, total 5"}, headers=AUTH)
    assert response.status_code == 422
    assert "couldn't read a purchase" in response.json()["detail"]
    assert "parsed" not in response.json()["detail"]


def test_model_returning_nothing_for_a_nonsense_note_is_not_a_422(settings, conn):
    llm = MockLLMClient(json_responses=[{"confidence": 0}, {"items": []}])
    result = Pipeline(settings, llm).ingest_text(conn, "qwerty asdf zxcv", SUBMITTED_AT)
    assert result.status == "nothing_to_record"


def test_retry_uses_stricter_prompt_and_recovers(settings):
    llm = MockLLMClient(json_responses=["I think this is a receipt", oil_change_json()])
    record = Extractor(llm).extract("oil change yesterday $89", SUBMITTED_AT, settings.tz)
    assert record.merchant == "Jiffy Lube"
    first_system, second_system = llm.calls[0][1], llm.calls[1][1]
    assert STRICT_RETRY_SUFFIX not in first_system
    assert second_system.endswith(STRICT_RETRY_SUFFIX)


def test_thinking_mode_leak_before_json_is_tolerated(settings):
    leaked = "<think>Let me work this out</think>\n" + '{"merchant": "Jiffy Lube", "total": 89, "items": []}'
    record = Extractor(MockLLMClient(json_responses=[leaked])).extract("x $89", SUBMITTED_AT, settings.tz)
    assert record.merchant == "Jiffy Lube"


def test_unparseable_output_is_extraction_error_but_empty_output_is_nothing_to_record(settings):
    with pytest.raises(ExtractionError) as unparsable:
        Extractor(MockLLMClient(json_responses=["x", "y"])).extract("t", SUBMITTED_AT, settings.tz)
    assert not isinstance(unparsable.value, NothingToRecord)
    with pytest.raises(NothingToRecord):
        Extractor(MockLLMClient(json_responses=[{}, {}])).extract("t", SUBMITTED_AT, settings.tz)


def test_partial_record_is_stored_with_inbox_questions_for_missing_fields(settings, conn):
    llm = MockLLMClient(json_responses=[{"items": [{"name": "headphones"}], "confidence": 0.8}])
    result = Pipeline(settings, llm).ingest_text(
        conn, "bought some headphones last week", SUBMITTED_AT
    )
    assert result.status == "stored"
    fields = {q["field_path"] for q in repo.get_questions(conn, result.record_id)}
    assert {"merchant", "occurred_date", "total"} <= fields


def test_extraction_failure_logs_type_but_not_text(settings, caplog):
    secret = "my private note SECRET-STRING-123"
    with caplog.at_level("WARNING", logger="jerry.extraction"):
        with pytest.raises(ExtractionError):
            Extractor(MockLLMClient(json_responses=["garbage " + secret, "{bad}"])).extract(
                secret, SUBMITTED_AT, settings.tz
            )
    assert "no_json_object" in caplog.text and "malformed_json" in caplog.text
    assert "SECRET-STRING" not in caplog.text
