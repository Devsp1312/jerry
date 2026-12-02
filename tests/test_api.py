from __future__ import annotations

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from jerry.api import create_app
from jerry.config import ConfigError
from jerry.llm import LLMUnavailable, MockLLMClient
from tests.conftest import AUTH, SUBMITTED_AT, oil_change_json

SUBMIT_AT = SUBMITTED_AT.isoformat()


def submit(client, text="oil change yesterday at Jiffy Lube $89", **extra):
    return client.post(
        "/v1/submit", json={"text": text, "submitted_at": SUBMIT_AT, **extra}, headers=AUTH
    )


def test_app_title_is_jerry(client):
    assert client.app.title == "Jerry Mac Service"
    assert client.get("/openapi.json").json()["info"]["title"] == "Jerry Mac Service"
    assert client.get("/healthz").json()["service"] == "jerry"


def test_auth_required(client):
    assert client.post("/v1/submit", json={"text": "x"}).status_code == 401
    assert client.get("/v1/inbox", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/v1/inbox", headers=AUTH).status_code == 200


def test_app_refuses_to_start_without_token(settings, llm):
    with pytest.raises(ConfigError):
        create_app(replace(settings, api_token=None), llm)
    create_app(replace(settings, api_token=None, disable_auth=True), llm)


def test_submit_text_returns_record(client, llm):
    llm.json_responses.append(oil_change_json())
    response = submit(client)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "stored"
    assert body["record"]["record"]["occurred_date"] == "2026-11-30"
    assert body["record"]["items"][0]["name"] == "Oil change"
    assert client.get(f"/v1/records/{body['record_id']}", headers=AUTH).json()["record"]["merchant"] == "Jiffy Lube"
    assert client.get("/v1/records/999", headers=AUTH).status_code == 404


def test_submit_excluded_document_is_skipped(client, llm):
    response = submit(client, "Bank statement. Routing number 021000021")
    assert response.json() == {
        "status": "skipped_excluded",
        "note": "Skipped excluded document",
        "record_id": None,
        "warnings": [],
        "record": None,
        "answer": None,
    }
    assert llm.calls == []


def test_submit_model_down_is_503_and_unparseable_is_422(settings):
    down = TestClient(create_app(settings, MockLLMClient(json_responses=[LLMUnavailable("x")])))
    assert submit(down).status_code == 503
    bad = TestClient(create_app(settings, MockLLMClient(json_responses=["nope", "nope"])))
    assert submit(bad).status_code == 422


def test_submit_validation(client):
    assert client.post("/v1/submit", json={"text": ""}, headers=AUTH).status_code == 422
    assert client.post("/v1/submit", json={"text": "x", "source_type": "email"}, headers=AUTH).status_code == 422


def test_naive_submitted_at_is_read_in_configured_timezone(client, llm):
    llm.json_responses.append(oil_change_json())
    body = client.post(
        "/v1/submit",
        json={"text": "oil change yesterday", "submitted_at": "2026-12-01T21:52:00"},
        headers=AUTH,
    ).json()
    assert body["record"]["record"]["occurred_date"] == "2026-11-30"


def test_inbox_list_and_answer_flow(client, llm):
    llm.json_responses.append({"merchant": "Wawa", "confidence": 0.9, "items": [{"name": "Coffee"}]})
    record_id = submit(client, "Wawa coffee").json()["record_id"]

    questions = client.get("/v1/inbox", headers=AUTH).json()["questions"]
    assert {q["field_path"] for q in questions} == {"occurred_date", "total"}
    total_q = next(q for q in questions if q["field_path"] == "total")
    assert total_q["record_merchant"] == "Wawa"

    answered = client.post(
        f"/v1/inbox/{total_q['id']}/answer", json={"value": "$4.25"}, headers=AUTH
    )
    assert answered.status_code == 200
    assert answered.json()["record"]["total"] == 4.25
    assert client.post(
        f"/v1/inbox/{total_q['id']}/answer", json={"value": "5"}, headers=AUTH
    ).status_code == 409
    assert client.post("/v1/inbox/999/answer", json={"value": "5"}, headers=AUTH).status_code == 404

    date_q = next(q for q in questions if q["field_path"] == "occurred_date")
    assert client.post(
        f"/v1/inbox/{date_q['id']}/answer", json={"value": "whenever"}, headers=AUTH
    ).status_code == 422
    assert client.post(f"/v1/inbox/{date_q['id']}/dismiss", headers=AUTH).json() == {"status": "dismissed"}
    assert client.get("/v1/inbox", headers=AUTH).json()["questions"] == []
    assert len(client.get("/v1/inbox?status=dismissed", headers=AUTH).json()["questions"]) == 1
    assert client.get("/v1/inbox?status=bogus", headers=AUTH).status_code == 422
    assert client.get(f"/v1/records/{record_id}", headers=AUTH).status_code == 200


def seed(client, llm):
    llm.json_responses.extend(
        [
            {"merchant": "Wawa", "category": "fuel", "occurred_date": "2026-11-30", "total": 31.45,
             "confidence": 0.9, "items": [{"name": "Unleaded gasoline"}]},
            oil_change_json(occurred_date_text=None, occurred_date="2026-11-15"),
            {"merchant": "Sunglass Hut", "category": "clothing", "occurred_date": "2026-06-15",
             "total": 150, "confidence": 0.9,
             "items": [{"name": "Polarized sunglasses", "brand": "Ray-Ban", "warranty_months": 24}]},
        ]
    )
    for text in ("wawa", "oil", "sunglasses"):
        assert submit(client, text).status_code == 200


def test_search(client, llm):
    seed(client, llm)
    results = client.get("/v1/search", params={"q": "wawa"}, headers=AUTH).json()["results"]
    assert [r["merchant"] for r in results] == ["Wawa"]
    assert [r["merchant"] for r in client.get("/v1/search", params={"q": "sunglass"}, headers=AUTH).json()["results"]] == ["Sunglass Hut"]
    assert [r["merchant"] for r in client.get("/v1/search", params={"q": "jiffy oil"}, headers=AUTH).json()["results"]] == ["Jiffy Lube"]
    recent = client.get("/v1/search", headers=AUTH).json()["results"]
    assert [r["merchant"] for r in recent] == ["Wawa", "Jiffy Lube", "Sunglass Hut"]
    fuel = client.get("/v1/search", params={"category": "fuel"}, headers=AUTH).json()["results"]
    assert [r["merchant"] for r in fuel] == ["Wawa"]
    ranged = client.get(
        "/v1/search", params={"date_from": "2026-11-01", "date_to": "2026-11-20"}, headers=AUTH
    ).json()["results"]
    assert [r["merchant"] for r in ranged] == ["Jiffy Lube"]
    assert client.get("/v1/search", params={"q": 'we"ird* NEAR ('}, headers=AUTH).status_code == 200
    assert client.get("/v1/search", params={"date_from": "x"}, headers=AUTH).status_code == 422


def test_ask_uses_matching_facts_and_the_local_model(client, llm):
    seed(client, llm)
    llm.text_responses.append("Your Ray-Ban warranty ends 2028-06-15.")
    response = client.post(
        "/v1/ask", json={"question": "when does my sunglasses warranty end"}, headers=AUTH
    )
    body = response.json()
    assert body["answer"] == "Your Ray-Ban warranty ends 2028-06-15."
    assert body["used_llm"] is True and len(body["record_ids"]) == 1
    _, system, user = llm.calls[-1]
    assert "2028-06-15" in user and "Sunglass Hut" in user and "Wawa" not in user
    assert "ONLY the facts" in system


def test_ask_with_no_matches_does_not_call_model(client, llm):
    seed(client, llm)
    calls = len(llm.calls)
    body = client.post("/v1/ask", json={"question": "when did I buy a unicycle"}, headers=AUTH).json()
    assert body["record_ids"] == [] and body["used_llm"] is False
    assert len(llm.calls) == calls


def test_ask_falls_back_to_facts_when_model_is_down(client, llm):
    seed(client, llm)
    llm.text_responses.append(LLMUnavailable("down"))
    body = client.post("/v1/ask", json={"question": "when did I buy Wawa"}, headers=AUTH).json()
    assert body["used_llm"] is False
    assert "Wawa" in body["answer"] and "2026-11-30" in body["answer"]
