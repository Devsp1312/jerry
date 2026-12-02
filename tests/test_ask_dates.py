from __future__ import annotations

from datetime import datetime, timezone

from jerry.dates import find_past_date_phrase
from jerry.search import NOT_FOUND, ask

from tests.conftest import SUBMITTED_AT
from tests.test_api import seed

# SUBMITTED_AT is Tuesday 2026-12-01 in New York, so "yesterday" is 2026-11-30 (the Wawa row).


def test_find_past_date_phrase_resolves_and_strips(settings):
    tz = settings.tz
    assert find_past_date_phrase("what did I buy yesterday", SUBMITTED_AT, tz) == (
        datetime(2026, 11, 30).date(),
        "what did I buy",
    )
    assert find_past_date_phrase("gas last Friday?", SUBMITTED_AT, tz)[0].isoformat() == "2026-11-27"
    assert find_past_date_phrase("3 days ago oil change", SUBMITTED_AT, tz)[0].isoformat() == "2026-11-28"
    assert find_past_date_phrase("what arrives tomorrow", SUBMITTED_AT, tz) is None
    assert find_past_date_phrase("when does my warranty end", SUBMITTED_AT, tz) is None


def test_ask_what_did_i_buy_yesterday_filters_by_date(client, conn, llm, settings):
    seed(client, llm)
    llm.text_responses.append("You bought gas at Wawa.")
    body = ask(conn, llm, "what did I buy yesterday", now=SUBMITTED_AT, tz=settings.tz)
    assert body["used_llm"] is True and len(body["record_ids"]) == 1
    _, _, user = llm.calls[-1]
    assert "Wawa" in user and "Jiffy" not in user and "Sunglass" not in user
    assert "2026-11-30 (Monday)" in user


def test_ask_with_no_purchase_on_that_day_is_not_found(client, conn, llm, settings):
    seed(client, llm)
    calls = len(llm.calls)
    body = ask(conn, llm, "what did I buy last Friday", now=SUBMITTED_AT, tz=settings.tz)
    assert body["answer"] == NOT_FOUND and body["used_llm"] is False
    assert len(llm.calls) == calls


def test_ask_falls_back_to_keywords_when_the_date_does_not_match(client, conn, llm, settings):
    seed(client, llm)
    llm.text_responses.append("Gas was 2026-11-30.")
    body = ask(conn, llm, "when did I buy gas wawa yesterday", now=SUBMITTED_AT, tz=settings.tz)
    assert body["used_llm"] is True and len(body["record_ids"]) == 1
    llm.text_responses.append("Oil change on 2026-11-15.")
    body = ask(conn, llm, "when was my oil change yesterday", now=SUBMITTED_AT, tz=settings.tz)
    assert len(body["record_ids"]) == 1


def test_ask_without_a_timezone_keeps_the_old_behaviour(client, conn, llm):
    seed(client, llm)
    body = ask(conn, llm, "what did I buy yesterday")
    assert body["answer"] == NOT_FOUND
