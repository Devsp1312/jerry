from __future__ import annotations

import pytest

from jerry.warranty_text import extract_warranty_durations, parse_duration_months


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Sony X80K comes with a 1 year limited warranty.", [12]),
        ("2-year warranty on all parts and labor", [24]),
        ("Warranty: 24 months from purchase", [24]),
        ("The warranty period is two years", [24]),
        ("Warranty of 90 days on refurbished units", [3]),
        ("1 year limited warranty. 5 year warranty on the compressor", [12, 60]),
        ("Warranty: 1-2 years depending on region", []),
        ("Warranty up to 3 years", []),
        ("30-day return policy with a 1 year warranty", [12]),
        ("Extended warranty plans cover 3 years", []),
        ("Geek Squad protection: 2 year warranty add-on", []),
        ("Lifetime limited warranty", []),
        ("Ships in 2 years, no warranty info", []),
        ("Warranty 45 days", []),
    ],
)
def test_extract_warranty_durations(text, expected):
    assert extract_warranty_durations(text) == expected


@pytest.mark.parametrize(
    "answer,expected",
    [
        ("2 years", 24),
        ("2-year", 24),
        ("18 months", 18),
        ("24", 24),
        ("one year.", 12),
        ("90 days", 3),
        ("lifetime", None),
        ("0", None),
        ("a couple of years", None),
        ("1000 years", None),
    ],
)
def test_parse_duration_months(answer, expected):
    assert parse_duration_months(answer) == expected
