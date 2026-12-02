"""Deterministic date resolution anchored on the submission time.

The model copies relative phrases verbatim ("yesterday", "last Friday"); this module turns
them into calendar dates in Dev's timezone so the model never does date arithmetic.
"""

from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timedelta, timezone, tzinfo

_WEEKDAYS = {name.lower(): idx for idx, name in enumerate(calendar.day_name)}

_NUMBER_WORDS = {
    "a": 1,
    "an": 1,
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
    "eleven": 11,
    "twelve": 12,
}
_NUM = r"(\d{1,3}|" + "|".join(_NUMBER_WORDS) + r")"
_WEEKDAY = r"(" + "|".join(sorted(_WEEKDAYS, key=len, reverse=True)) + r")"

_ISO_RE = re.compile(r"^\s*(\d{4})-(\d{2})-(\d{2})(?:[T ].*)?$")
_ABSOLUTE_FORMATS = ("%m/%d/%Y", "%m/%d/%y", "%b %d, %Y", "%B %d, %Y", "%b %d %Y", "%B %d %Y", "%d %b %Y", "%d %B %Y")

MIN_PLAUSIBLE_DATE = date(2000, 1, 1)


def local_today(submitted_at: datetime, tz: tzinfo) -> date:
    if submitted_at.tzinfo is None:
        submitted_at = submitted_at.replace(tzinfo=timezone.utc)
    return submitted_at.astimezone(tz).date()


def _count(token: str) -> int:
    return int(token) if token.isdigit() else _NUMBER_WORDS[token]


def _previous_weekday(today: date, weekday: int) -> date:
    delta = (today.weekday() - weekday) % 7
    return today - timedelta(days=delta or 7)


def _next_weekday(today: date, weekday: int) -> date:
    delta = (weekday - today.weekday()) % 7
    return today + timedelta(days=delta or 7)


def resolve_relative_date(
    text: str, submitted_at: datetime, tz: tzinfo, prefer: str = "past"
) -> date | None:
    """Resolve a relative phrase found in `text`; None if there is none or it is ambiguous.

    A bare weekday ("Friday") resolves to the most recent one before today when `prefer`
    is "past" and to the next one after today when it is "future".
    """
    lowered = text.lower()
    today = local_today(submitted_at, tz)

    if re.search(r"\bday before yesterday\b", lowered):
        return today - timedelta(days=2)
    if re.search(r"\bday after tomorrow\b", lowered):
        return today + timedelta(days=2)
    if re.search(r"\byesterday\b", lowered):
        return today - timedelta(days=1)
    if re.search(r"\btomorrow\b", lowered):
        return today + timedelta(days=1)
    if re.search(r"\b(today|tonight|this morning|this afternoon|this evening)\b", lowered):
        return today

    ago = re.search(rf"\b{_NUM}\s+(day|days|week|weeks)\s+ago\b", lowered)
    if ago:
        days = _count(ago.group(1)) * (7 if ago.group(2).startswith("week") else 1)
        return today - timedelta(days=days)
    ahead = re.search(rf"\bin\s+{_NUM}\s+(day|days|week|weeks)\b", lowered)
    if ahead:
        days = _count(ahead.group(1)) * (7 if ahead.group(2).startswith("week") else 1)
        return today + timedelta(days=days)

    last = re.search(rf"\b(?:last|this past)\s+{_WEEKDAY}\b", lowered)
    if last:
        return _previous_weekday(today, _WEEKDAYS[last.group(1)])
    upcoming = re.search(rf"\bnext\s+{_WEEKDAY}\b", lowered)
    if upcoming:
        return _next_weekday(today, _WEEKDAYS[upcoming.group(1)])
    bare = re.search(rf"\b{_WEEKDAY}\b", lowered)
    if bare:
        weekday = _WEEKDAYS[bare.group(1)]
        return _next_weekday(today, weekday) if prefer == "future" else _previous_weekday(today, weekday)
    return None


_PAST_PHRASE_RE = re.compile(
    rf"\b(?:day before yesterday|yesterday|today|tonight"
    rf"|{_NUM}\s+(?:day|days|week|weeks)\s+ago"
    rf"|(?:last|this past)\s+{_WEEKDAY}"
    rf"|(?:on\s+)?{_WEEKDAY})\b",
    re.IGNORECASE,
)


def find_past_date_phrase(
    text: str, submitted_at: datetime, tz: tzinfo
) -> tuple[date, str] | None:
    """Find a phrase like "yesterday" or "last Friday" in a question.

    Returns the resolved calendar date and the text with the phrase removed, or None.
    Only past-looking phrases are matched, so "tomorrow" and "next Friday" are left alone.
    """
    match = _PAST_PHRASE_RE.search(text)
    if match is None:
        return None
    resolved = resolve_relative_date(match.group(0), submitted_at, tz)
    if resolved is None:
        return None
    remaining = f"{text[: match.start()]} {text[match.end() :]}"
    return resolved, " ".join(remaining.split())


def parse_absolute_date(value: str) -> date | None:
    iso = _ISO_RE.match(value)
    if iso:
        try:
            return date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
        except ValueError:
            return None
    cleaned = value.strip().replace("Sept", "Sep")
    for fmt in _ABSOLUTE_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    return None


def resolve_date_expression(
    value: str | None, submitted_at: datetime, tz: tzinfo, prefer: str = "past"
) -> date | None:
    """Resolve an absolute date or a relative phrase against the submission time."""
    if value is None or not str(value).strip():
        return None
    absolute = parse_absolute_date(str(value))
    if absolute is not None:
        return absolute
    return resolve_relative_date(str(value), submitted_at, tz, prefer=prefer)


def is_plausible_purchase_date(value: date, submitted_at: datetime, tz: tzinfo) -> bool:
    """Purchases cannot be long before 2000 or after tomorrow (allows timezone skew)."""
    return MIN_PLAUSIBLE_DATE <= value <= local_today(submitted_at, tz) + timedelta(days=1)


def add_months(start: date, months: int) -> date:
    index = start.year * 12 + (start.month - 1) + months
    year, month = divmod(index, 12)
    month += 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)
