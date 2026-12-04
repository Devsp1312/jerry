from __future__ import annotations

from dataclasses import replace

import httpx
import pytest
from fastapi.testclient import TestClient

from jerry.api import create_app
from jerry.config import Settings
from jerry.extraction import SYSTEM_PROMPT, ExtractionError, Extractor, InputTooLarge
from jerry.llm import LLMTimeout, LLMUnavailable, MockLLMClient, OllamaClient
from tests.conftest import AUTH, SUBMITTED_AT, oil_change_json


def fake_receipt(lines: int) -> str:
    return "\n".join(f"FAKE ITEM {i} 1 @ 1.99" for i in range(lines))


def test_too_many_lines_is_rejected_before_the_model_is_called(settings):
    llm = MockLLMClient(json_responses=[oil_change_json()])
    extractor = Extractor(llm, max_lines=10)
    with pytest.raises(InputTooLarge, match="smaller parts"):
        extractor.extract(fake_receipt(11), SUBMITTED_AT, settings.tz)
    assert llm.calls == []


def test_too_many_characters_is_rejected_before_the_model_is_called(settings):
    llm = MockLLMClient(json_responses=[oil_change_json()])
    with pytest.raises(InputTooLarge):
        Extractor(llm, max_chars=100).extract("x" * 101, SUBMITTED_AT, settings.tz)
    assert llm.calls == []


def test_blank_lines_do_not_count_toward_the_line_limit(settings):
    llm = MockLLMClient(json_responses=[oil_change_json()])
    text = "\n\n".join(["Jiffy Lube oil change $89"] * 5)
    Extractor(llm, max_lines=5).extract(text, SUBMITTED_AT, settings.tz)
    assert len(llm.calls) == 1


def test_model_timeout_becomes_a_clear_input_too_large_error(settings):
    llm = MockLLMClient(json_responses=[LLMTimeout("slow")])
    with pytest.raises(InputTooLarge, match="took too long"):
        Extractor(llm).extract("Jiffy Lube $89", SUBMITTED_AT, settings.tz)
    assert len(llm.calls) == 1


def test_each_attempt_gets_only_the_remaining_budget(settings):
    llm = MockLLMClient(json_responses=["nope", oil_change_json()])
    Extractor(llm, budget_s=100.0).extract("Jiffy Lube $89", SUBMITTED_AT, settings.tz)
    first, second = llm.timeouts
    assert 99 < first <= 100
    assert second <= first


def test_no_retry_when_too_little_budget_is_left(settings):
    llm = MockLLMClient(json_responses=["nope", oil_change_json()])
    with pytest.raises(ExtractionError):
        Extractor(llm, budget_s=10.0).extract("Jiffy Lube $89", SUBMITTED_AT, settings.tz)
    assert len(llm.calls) == 1


def test_unavailable_model_still_propagates(settings):
    llm = MockLLMClient(json_responses=[LLMUnavailable("down")])
    with pytest.raises(LLMUnavailable):
        Extractor(llm).extract("Jiffy Lube $89", SUBMITTED_AT, settings.tz)


def test_prompt_asks_for_short_output():
    assert "Leave out every key whose value would be null" in SYSTEM_PROMPT


def test_missing_null_keys_still_produce_a_record(settings):
    llm = MockLLMClient(json_responses=[{"merchant": "Fake Mart", "total": 5.0, "items": [{"name": "Gum"}]}])
    record = Extractor(llm).extract("Fake Mart gum $5", SUBMITTED_AT, settings.tz)
    assert record.merchant == "Fake Mart"
    assert record.items[0].quantity == 1.0 and record.items[0].unit_price is None


def test_submit_oversize_text_is_413_with_a_clear_message(settings):
    llm = MockLLMClient()
    client = TestClient(create_app(replace(settings, max_extract_lines=5), llm))
    response = client.post("/v1/submit", json={"text": fake_receipt(6)}, headers=AUTH)
    assert response.status_code == 413
    assert "smaller parts" in response.json()["detail"]
    assert llm.calls == []


def test_submit_model_timeout_is_413_not_503(settings):
    llm = MockLLMClient(json_responses=[LLMTimeout("slow")])
    client = TestClient(create_app(settings, llm))
    response = client.post("/v1/submit", json={"text": "Jiffy Lube $89"}, headers=AUTH)
    assert response.status_code == 413
    assert "took too long" in response.json()["detail"]


def test_ollama_client_uses_the_shorter_of_budget_and_configured_timeout(settings):
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(dict(request.extensions["timeout"]))
        return httpx.Response(200, json={"message": {"content": "{}"}})

    client = OllamaClient(
        replace(settings, ollama_timeout_s=120.0), httpx.Client(transport=httpx.MockTransport(handler))
    )
    client.complete_json("s", "u", timeout=40.0)
    client.complete_json("s", "u", timeout=500.0)
    client.complete_json("s", "u")
    assert [t["read"] for t in seen] == [40.0, 120.0, 120.0]


def test_ollama_read_timeout_maps_to_llm_timeout(settings):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    client = OllamaClient(settings, httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(LLMTimeout):
        client.complete_json("s", "u")


def test_settings_read_limits_from_env():
    s = Settings.from_env(
        {"JERRY_MAX_EXTRACT_CHARS": "1234", "JERRY_MAX_EXTRACT_LINES": "7", "JERRY_EXTRACT_BUDGET_S": "99"}
    )
    assert (s.max_extract_chars, s.max_extract_lines, s.extract_budget_s) == (1234, 7, 99.0)
