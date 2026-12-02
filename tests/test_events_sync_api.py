from __future__ import annotations

from tests.conftest import AUTH, SUBMITTED_AT, oil_change_json
from tests.test_api import seed

SUBMIT_AT = SUBMITTED_AT.isoformat()


def order_json():
    return {
        "merchant": "BrightBuy", "category": "electronics", "occurred_date": "2026-11-20",
        "total": 140.39, "delivery_eta": "2026-12-04", "return_deadline": "2026-12-20",
        "confidence": 0.9,
        "items": [{"name": "Headphones", "brand": "Aurora", "warranty_months": 24}],
    }


def submit_order(client, llm):
    llm.json_responses.append(order_json())
    r = client.post("/v1/submit", json={"text": "order", "submitted_at": SUBMIT_AT}, headers=AUTH)
    assert r.status_code == 200
    return r.json()


def test_events_are_listed_then_marked_synced(client, llm):
    submit_order(client, llm)
    events = client.get("/v1/events", headers=AUTH).json()["events"]
    assert {e["event_type"] for e in events} == {"delivery", "return_deadline", "warranty_expiry"}
    assert all(e["sync_state"] == "pending_write" and e["record_merchant"] == "BrightBuy" for e in events)
    first = events[0]["id"]
    ok = client.post(f"/v1/events/{first}/synced", json={"calendar_event_id": "EK-1"}, headers=AUTH)
    assert ok.status_code == 200
    assert len(client.get("/v1/events", headers=AUTH).json()["events"]) == 2
    synced = client.get("/v1/events", params={"state": "synced"}, headers=AUTH).json()["events"]
    assert [(e["id"], e["calendar_event_id"]) for e in synced] == [(first, "EK-1")]
    again = client.post(f"/v1/events/{first}/synced", json={"calendar_event_id": "EK-2"}, headers=AUTH)
    assert again.status_code == 409


def test_declined_events_do_not_come_back(client, llm):
    bundle = submit_order(client, llm)["record"]
    event = bundle["events"][0]
    assert client.post(f"/v1/events/{event['id']}/declined", headers=AUTH).status_code == 200
    assert client.post("/v1/events/9999/declined", headers=AUTH).status_code == 409
    declined = client.get("/v1/events", params={"state": "declined"}, headers=AUTH).json()["events"]
    assert [e["id"] for e in declined] == [event["id"]]


def test_events_require_auth_and_valid_state(client):
    assert client.get("/v1/events").status_code == 401
    assert client.get("/v1/events", params={"state": "x"}, headers=AUTH).status_code == 422
    assert client.post("/v1/events/1/synced", json={"calendar_event_id": "x"}).status_code == 401


def test_sync_returns_bundles_within_the_window_with_paging(client, llm):
    seed(client, llm)
    body = client.get("/v1/sync", params={"days": 3650}, headers=AUTH).json()
    assert body["total"] == 3 and len(body["records"]) == 3
    assert {"record", "items", "warranties", "events", "inbox_questions"} <= set(body["records"][0])
    page = client.get("/v1/sync", params={"days": 3650, "limit": 2, "offset": 2}, headers=AUTH).json()
    assert page["total"] == 3 and len(page["records"]) == 1
    recent = client.get("/v1/sync", params={"days": 1}, headers=AUTH).json()
    assert recent["records"] == [] or all(r["record"]["occurred_date"] >= recent["since"] for r in recent["records"])


def test_sync_excludes_old_records(client, llm):
    llm.json_responses.append(oil_change_json(occurred_date_text=None, occurred_date="2020-01-05"))
    client.post("/v1/submit", json={"text": "old", "submitted_at": SUBMIT_AT}, headers=AUTH)
    assert client.get("/v1/sync", headers=AUTH).json()["total"] == 0
    assert client.get("/v1/sync", params={"days": 3650}, headers=AUTH).json()["total"] == 1
