from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from jerry.dates import (
    add_months,
    is_plausible_purchase_date,
    resolve_date_expression,
    resolve_relative_date,
)

NY = ZoneInfo("America/New_York")
# Tuesday 2026-12-01 21:52 New York (already Dec 2 in UTC).
NOW = datetime(2026, 12, 2, 2, 52, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "phrase,expected",
    [
        ("yesterday", date(2026, 11, 30)),
        ("oil change yesterday at Jiffy Lube", date(2026, 11, 30)),
        ("the day before yesterday", date(2026, 11, 29)),
        ("today", date(2026, 12, 1)),
        ("tomorrow", date(2026, 12, 2)),
        ("3 days ago", date(2026, 11, 28)),
        ("two weeks ago", date(2026, 11, 17)),
        ("a week ago", date(2026, 11, 24)),
        ("in 5 days", date(2026, 12, 6)),
        ("last Friday", date(2026, 11, 27)),
        ("last Tuesday", date(2026, 11, 24)),
        ("Monday", date(2026, 11, 30)),
        ("next Friday", date(2026, 12, 4)),
    ],
)
def test_relative_dates_use_local_submission_time(phrase, expected):
    assert resolve_relative_date(phrase, NOW, NY) == expected


def test_local_date_differs_from_utc_date():
    assert NOW.date() == date(2026, 12, 2)
    assert resolve_relative_date("today", NOW, NY) == date(2026, 12, 1)


def test_bare_weekday_can_prefer_future():
    assert resolve_relative_date("Friday", NOW, NY, prefer="future") == date(2026, 12, 4)


@pytest.mark.parametrize("phrase", ["last week", "sometime", "", "last month"])
def test_ambiguous_phrases_are_not_resolved(phrase):
    assert resolve_relative_date(phrase, NOW, NY) is None


@pytest.mark.parametrize(
    "value,expected",
    [
        ("2026-11-15", date(2026, 11, 15)),
        ("2026-11-15T10:00:00Z", date(2026, 11, 15)),
        ("11/15/2026", date(2026, 11, 15)),
        ("Nov 15, 2026", date(2026, 11, 15)),
        ("yesterday", date(2026, 11, 30)),
        ("2026-13-45", None),
        (None, None),
    ],
)
def test_resolve_date_expression(value, expected):
    assert resolve_date_expression(value, NOW, NY) == expected


def test_plausibility_window():
    assert is_plausible_purchase_date(date(2026, 11, 30), NOW, NY)
    assert not is_plausible_purchase_date(date(2027, 1, 1), NOW, NY)
    assert not is_plausible_purchase_date(date(1990, 1, 1), NOW, NY)


def test_add_months_clamps_to_month_end():
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert add_months(date(2026, 12, 1), 12) == date(2027, 12, 1)
    assert add_months(date(2024, 2, 29), 12) == date(2025, 2, 28)
