"""Turn warranty durations written in prose ("2-year limited warranty") into months."""

from __future__ import annotations

import re

MAX_MONTHS = 600

_NUMBER_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "twelve": 12,
    "eighteen": 18,
    "twenty": 20,
    "twenty-four": 24,
    "thirty": 30,
    "thirty-six": 36,
}
_NUMBER = r"\d{1,3}|" + "|".join(sorted(_NUMBER_WORDS, key=len, reverse=True))
_UNIT = r"years?|yrs?|months?|mos?|days?"
DURATION_RE = re.compile(rf"(?<![\w.])({_NUMBER})(?:\s+|\s*-\s*)({_UNIT})\b", re.IGNORECASE)
_RANGE_BEFORE = re.compile(r"(?:\d|\bto|\bor|[-–—])\s*$", re.IGNORECASE)
_NOT_WARRANTY_AFTER = re.compile(r"^\W{0,3}(?:\w+\W+){0,3}?(return|refund|trial|money)", re.IGNORECASE)
_SENTENCE_SPLIT = re.compile(r"(?<=[a-z0-9\)])[.!?]\s+|[\n;|•]+", re.IGNORECASE)
_EXCLUDED_SENTENCE = re.compile(
    r"\b(extended|protection plan|service plan|care plan|applecare|geek squad|"
    r"accidental|add[- ]on|renew|subscription)\b",
    re.IGNORECASE,
)
_NEGATED = re.compile(r"\b(?:no|without|not|void|voids|expired)\b\W+(?:\w+\W+){0,2}warrant", re.IGNORECASE)
_WINDOW = 70


def to_months(amount: int, unit: str) -> int | None:
    """Convert an amount and a unit word to whole months; None when it does not map cleanly."""
    unit = unit.lower()
    if unit.startswith("y"):
        months = amount * 12
    elif unit.startswith("m"):
        months = amount
    elif unit.startswith("d"):
        if amount % 30 != 0:
            return None
        months = amount // 30
    else:
        return None
    return months if 0 < months <= MAX_MONTHS else None


def _amount(token: str) -> int | None:
    token = token.lower()
    if token.isdigit():
        return int(token)
    return _NUMBER_WORDS.get(token)


def parse_duration_months(text: str) -> int | None:
    """Parse a short answer such as "2 years", "18 months" or "24" (bare numbers are months)."""
    cleaned = text.strip().lower().rstrip(".")
    if re.fullmatch(r"\d{1,3}", cleaned):
        months = int(cleaned)
        return months if 0 < months <= MAX_MONTHS else None
    match = DURATION_RE.fullmatch(cleaned.replace("-", " "))
    if match is None:
        match = DURATION_RE.fullmatch(cleaned)
    if match is None:
        return None
    amount = _amount(match.group(1))
    return to_months(amount, match.group(2)) if amount is not None else None


def extract_warranty_durations(text: str) -> list[int]:
    """Return the distinct warranty lengths (in months) the text states, in order of appearance.

    A duration only counts when it sits within a short window of the word "warranty", is not
    a range ("1 to 2 years"), and the sentence is not about extended plans or return windows.
    """
    found: list[int] = []
    for sentence in _SENTENCE_SPLIT.split(text):
        lowered = sentence.lower()
        if (
            "warrant" not in lowered
            or _EXCLUDED_SENTENCE.search(sentence)
            or _NEGATED.search(sentence)
        ):
            continue
        anchors = [m.start() for m in re.finditer("warrant", lowered)]
        for match in DURATION_RE.finditer(sentence):
            if not any(abs(match.start() - a) <= _WINDOW for a in anchors):
                continue
            if _RANGE_BEFORE.search(sentence[: match.start()]):
                continue
            if _NOT_WARRANTY_AFTER.match(sentence[match.end() :]):
                continue
            amount = _amount(match.group(1))
            months = to_months(amount, match.group(2)) if amount is not None else None
            if months is not None and months not in found:
                found.append(months)
    return found
