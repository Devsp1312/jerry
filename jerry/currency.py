"""Jerry supports exactly two currencies: USD and INR.

Rules, in order (the input text beats the model, because the model is the weaker witness):
1. Markers in the submitted text decide. Only ``$``/``US$``/``USD``/"dollar" means USD; only
   ``₹``/``Rs``/``Rs.``/``INR``/"rupee" means INR.
2. If the text has both kinds of marker, or no marker at all, the model's currency is used when
   it is USD or INR (``$``/``₹``/``Rs`` and the words are mapped to the code first).
3. Anything else (euros, pounds, CAD, a missing currency next to an amount) is stored with the
   configured default currency (USD unless ``JERRY_DEFAULT_CURRENCY=INR``) and an inbox question
   asks Dev "USD or INR?". Nothing is guessed silently.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

SUPPORTED = ("USD", "INR")

_USD_WORDS = {"usd", "us$", "usd$", "$", "dollar", "dollars", "us dollar", "us dollars", "bucks"}
_INR_WORDS = {
    "inr", "₹", "rs", "rs.", "rupee", "rupees", "indian rupee", "indian rupees", "रु", "रू", "₨",
}

_INR_MARK = re.compile(r"₹|₨|\bINR\b|\bRs\.?(?=\s*\d|\b)|\brupees?\b|रु", re.IGNORECASE)
_USD_MARK = re.compile(r"(?<![A-Za-z])US\$|(?<![A-Za-z])\$|\bUSD\b|\bdollars?\b", re.IGNORECASE)
_OTHER_MARK = re.compile(
    r"€|£|¥|₩|₽|₺|₫|฿|\b(?:EUR|GBP|JPY|CNY|CAD|AUD|NZD|CHF|MXN|SGD|HKD|AED|SAR|KRW)\b|"
    r"(?<![Uu][Ss])(?<=[A-Za-z])\$|\b(?:euros?|pounds?|yen)\b",
    re.IGNORECASE,
)


def normalize_currency(value: object) -> str | None:
    """Map a symbol, code or word to ``USD`` or ``INR``; ``None`` for anything else."""
    if not isinstance(value, str):
        return None
    key = " ".join(value.strip().lower().split())
    if key in _USD_WORDS:
        return "USD"
    if key in _INR_WORDS:
        return "INR"
    return None


@dataclass(frozen=True)
class TextCurrency:
    """What the submitted text itself says about the currency."""

    code: str | None  # "USD" / "INR" when the markers agree
    mixed: bool = False  # both USD and INR markers
    other: bool = False  # only unsupported markers (euro, pound, CAD, ...)


def detect_currency(text: str | None) -> TextCurrency:
    if not text:
        return TextCurrency(None)
    has_inr = bool(_INR_MARK.search(text))
    scrubbed = _OTHER_MARK.sub(" ", text)
    has_usd = bool(_USD_MARK.search(scrubbed))
    has_other = bool(_OTHER_MARK.search(text))
    if has_inr and has_usd:
        return TextCurrency(None, mixed=True)
    if has_inr and not has_other:
        return TextCurrency("INR")
    if has_usd and not has_other:
        return TextCurrency("USD")
    if has_other and not (has_inr or has_usd):
        return TextCurrency(None, other=True)
    if has_other:
        return TextCurrency(None, mixed=True)
    return TextCurrency(None)


def supported_default(value: str | None) -> str:
    return normalize_currency(value) or "USD"


@dataclass(frozen=True)
class Decision:
    currency: str
    warning: str | None  # currency_unsupported | currency_ambiguous | currency_unknown | None


def decide_currency(
    model_value: str | None, source_text: str | None, default: str, has_amounts: bool
) -> Decision:
    default = supported_default(default)
    seen = detect_currency(source_text)
    model = normalize_currency(model_value)
    if seen.code:
        return Decision(seen.code, None)
    if seen.other:
        return Decision(default, "currency_unsupported")
    if seen.mixed:
        return Decision(model or default, "currency_ambiguous" if model is None else None)
    if model:
        return Decision(model, None)
    if model_value and model_value.strip():
        return Decision(default, "currency_unsupported")
    return Decision(default, "currency_unknown" if has_amounts else None)


def group_digits(amount: float, currency: str) -> str:
    """12345.5 -> "12,345.50" (USD) or "12,345.50"; 123456 INR -> "1,23,456.00"."""
    whole, _, frac = f"{abs(amount):.2f}".partition(".")
    if currency == "INR" and len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts: list[str] = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ",".join(parts + [tail])
    else:
        whole = f"{int(whole):,}"
    return f"{whole}.{frac}"


def format_money(amount: float | None, currency: str | None) -> str | None:
    if amount is None:
        return None
    code = normalize_currency(currency) or "USD"
    sign = "-" if amount < 0 else ""
    symbol = "₹" if code == "INR" else "$"
    return f"{sign}{symbol}{group_digits(amount, code)}"
