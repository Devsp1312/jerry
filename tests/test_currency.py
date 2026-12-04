from __future__ import annotations

import pytest

from jerry import repository as repo
from jerry.currency import (
    decide_currency,
    detect_currency,
    format_money,
    normalize_currency,
)
from jerry.extraction import SYSTEM_PROMPT
from jerry.inbox import InboxValidation, answer_question
from jerry.pipeline import Pipeline
from tests.conftest import SUBMITTED_AT, oil_change_json


@pytest.mark.parametrize(
    "value,expected",
    [
        ("$", "USD"), ("usd", "USD"), ("US$", "USD"), ("Dollars", "USD"),
        ("₹", "INR"), ("Rs", "INR"), ("Rs.", "INR"), ("inr", "INR"), ("Rupees", "INR"),
        ("EUR", None), ("€", None), ("CAD", None), ("", None), (None, None), (5, None),
    ],
)
def test_normalize_currency(value, expected):
    assert normalize_currency(value) == expected


@pytest.mark.parametrize(
    "text,code,mixed,other",
    [
        ("oil change $89", "USD", False, False),
        ("Total USD 12.00", "USD", False, False),
        ("US$20 at the airport", "USD", False, False),
        ("Rs. 1,200 groceries", "INR", False, False),
        ("₹1,23,456 laptop", "INR", False, False),
        ("Total INR 500", "INR", False, False),
        ("paid 5 rupees", "INR", False, False),
        ("$5 or ₹400", None, True, False),
        ("€12.50 at the cafe", None, False, True),
        ("C$20 in Toronto", None, False, True),
        ("Total 89", None, False, False),
    ],
)
def test_detect_currency(text, code, mixed, other):
    seen = detect_currency(text)
    assert (seen.code, seen.mixed, seen.other) == (code, mixed, other)


def test_text_markers_beat_the_model():
    assert decide_currency("USD", "Total ₹500", "USD", True).currency == "INR"
    assert decide_currency("INR", "oil change $89", "USD", True).currency == "USD"
    assert decide_currency("INR", "oil change $89", "USD", True).warning is None


def test_model_used_when_text_has_no_marker():
    assert decide_currency("₹", "Total 500", "USD", True).currency == "INR"
    assert decide_currency("usd", "Total 500", "INR", True).currency == "USD"


def test_unsupported_or_missing_currency_uses_default_and_warns():
    assert decide_currency("EUR", "Total 500", "USD", True) == decide_currency("EUR", "x", "USD", True)
    d = decide_currency("EUR", "Total 12", "USD", True)
    assert (d.currency, d.warning) == ("USD", "currency_unsupported")
    d = decide_currency(None, "café €12", "INR", True)
    assert (d.currency, d.warning) == ("INR", "currency_unsupported")
    d = decide_currency(None, "Total 12", "USD", True)
    assert (d.currency, d.warning) == ("USD", "currency_unknown")
    assert decide_currency(None, "no money here", "USD", False).warning is None
    d = decide_currency(None, "$5 and ₹400", "USD", True)
    assert (d.currency, d.warning) == ("USD", "currency_ambiguous")


def test_default_currency_is_forced_to_a_supported_one(monkeypatch):
    from jerry.config import Settings

    assert Settings.from_env({"JERRY_DEFAULT_CURRENCY": "eur"}).default_currency == "USD"
    assert Settings.from_env({"JERRY_DEFAULT_CURRENCY": "inr"}).default_currency == "INR"


def test_format_money_groups_like_each_country():
    assert format_money(123456, "INR") == "₹1,23,456.00"
    assert format_money(12345678.5, "INR") == "₹1,23,45,678.50"
    assert format_money(999, "INR") == "₹999.00"
    assert format_money(1234567.891, "USD") == "$1,234,567.89"
    assert format_money(-1234, "INR") == "-₹1,234.00"
    assert format_money(5, "EUR") == "$5.00"
    assert format_money(None, "USD") is None


def test_prompt_only_offers_usd_and_inr():
    assert '"USD"|"INR"' in SYSTEM_PROMPT
    assert "₹" in SYSTEM_PROMPT and "Rs" in SYSTEM_PROMPT


def make_pipeline(settings, llm):
    return Pipeline(settings, llm)


def questions(conn, result):
    return {q["field_path"]: q for q in repo.get_questions(conn, result.record_id)}


def test_rupee_receipt_is_stored_as_inr_without_a_question(settings, conn, llm):
    llm.json_responses.append(oil_change_json(total="₹1,23,456", currency="USD"))
    result = make_pipeline(settings, llm).ingest_text(conn, "Laptop at Croma ₹1,23,456", SUBMITTED_AT)
    record = repo.get_record(conn, result.record_id)
    assert (record["currency"], record["total"]) == ("INR", 123456.0)
    assert "currency" not in questions(conn, result)


def test_dollar_receipt_is_stored_as_usd(settings, conn, llm):
    llm.json_responses.append(oil_change_json(currency="INR"))
    result = make_pipeline(settings, llm).ingest_text(conn, "oil change $89", SUBMITTED_AT)
    assert repo.get_record(conn, result.record_id)["currency"] == "USD"
    assert "currency" not in questions(conn, result)


def test_euro_receipt_asks_which_currency(settings, conn, llm):
    llm.json_responses.append(oil_change_json(total="12.50", currency="EUR"))
    result = make_pipeline(settings, llm).ingest_text(conn, "Cafe Roma €12.50", SUBMITTED_AT)
    assert repo.get_record(conn, result.record_id)["currency"] == "USD"
    assert "currency_unsupported" in result.warnings
    question = questions(conn, result)["currency"]
    assert "USD or INR" in question["prompt"] and question["suggested_value"] == "USD"


def test_answering_the_currency_question_updates_the_record(settings, conn, llm):
    llm.json_responses.append(oil_change_json(total="500", currency=None))
    result = make_pipeline(settings, llm).ingest_text(conn, "Taxi total 500", SUBMITTED_AT)
    question = questions(conn, result)["currency"]
    answer_question(conn, question["id"], "Rs", settings.tz)
    assert repo.get_record(conn, result.record_id)["currency"] == "INR"


@pytest.mark.parametrize("answer", ["EUR", "pounds", "", "yen"])
def test_currency_answer_must_be_usd_or_inr(settings, conn, llm, answer):
    llm.json_responses.append(oil_change_json(total="500", currency=None))
    result = make_pipeline(settings, llm).ingest_text(conn, "Taxi total 500", SUBMITTED_AT)
    question = questions(conn, result)["currency"]
    with pytest.raises(InboxValidation):
        answer_question(conn, question["id"], answer, settings.tz)


@pytest.mark.parametrize(
    "raw,expected",
    [("₹1,23,456", 123456.0), ("1,23,456.50", 123456.5), ("Rs. 12,34,567", 1234567.0), ("$1,234.50", 1234.5), ("₹999", 999.0)],
)
def test_parse_money_accepts_indian_grouping(raw, expected):
    from jerry.extraction import parse_money

    assert parse_money(raw) == expected


def kettle_json(**overrides):
    """What the local model actually returned live for 'bought a test kettle for ₹1,23,456':
    the price only on the item, no total, and the default currency."""
    data = {
        "merchant": "TESTMART", "occurred_date": "2026-12-01", "currency": "USD",
        "order_number": "TEST-0002",
        "items": [{"name": "test kettle", "quantity": 1, "unit_price": 123456, "warranty_months": 12}],
        "confidence": 0.9,
    }
    data.update(overrides)
    return data


def test_total_is_derived_from_the_item_price_when_the_model_omits_it(settings, conn, llm):
    llm.json_responses.append(kettle_json())
    text = "TEST DATA: TESTMART order TEST-0002 bought a test kettle for ₹1,23,456 on 2026-12-01"
    result = make_pipeline(settings, llm).ingest_text(conn, text, SUBMITTED_AT)
    record = repo.get_record(conn, result.record_id)
    assert (record["currency"], record["total"]) == ("INR", 123456.0)
    assert "total_derived" in record["extra"] and "from_item_prices" in str(record["extra"])
    assert format_money(record["total"], "INR") == "₹1,23,456.00"


def test_usd_total_is_derived_the_same_way(settings, conn, llm):
    llm.json_responses.append(kettle_json(items=[{"name": "kettle", "quantity": 2, "unit_price": "$1,234.50"}]))
    result = make_pipeline(settings, llm).ingest_text(conn, "TEST DATA: 2 kettles at $1,234.50 each", SUBMITTED_AT)
    record = repo.get_record(conn, result.record_id)
    assert (record["currency"], record["total"]) == ("USD", 2469.0)


def test_a_stated_total_is_never_overridden(settings, conn, llm):
    llm.json_responses.append(kettle_json(total="$30.70", items=[{"name": "kettle", "unit_price": 25}]))
    result = make_pipeline(settings, llm).ingest_text(conn, "TEST DATA: kettle $25 total $30.70", SUBMITTED_AT)
    record = repo.get_record(conn, result.record_id)
    assert record["total"] == 30.7 and "total_derived" not in record["extra"]


def test_subtotal_plus_tax_becomes_the_total(settings, conn, llm):
    llm.json_responses.append(kettle_json(items=[{"name": "kettle"}], subtotal=100, tax=8.25))
    result = make_pipeline(settings, llm).ingest_text(conn, "TEST DATA: kettle $100 plus $8.25 tax", SUBMITTED_AT)
    assert repo.get_record(conn, result.record_id)["total"] == 108.25


def test_no_prices_means_no_invented_total(settings, conn, llm):
    llm.json_responses.append(kettle_json(items=[{"name": "kettle"}]))
    result = make_pipeline(settings, llm).ingest_text(conn, "TEST DATA: bought a kettle at TESTMART", SUBMITTED_AT)
    assert repo.get_record(conn, result.record_id)["total"] is None


def test_prompt_tells_the_model_to_fill_total():
    assert "put it in total" in SYSTEM_PROMPT
