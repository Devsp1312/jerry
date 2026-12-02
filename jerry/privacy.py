"""Hard exclusion gate: runs on input text and on model output before any DB write.

Policy (see the plan, section 6):
- Full card numbers (13-19 digit, Luhn-valid) are masked; only the last four digits survive.
- CVV/CVC values are masked.
- Bank/brokerage statements, account and routing numbers, government IDs, SSNs,
  passwords/2FA codes and medical records cause the whole input to be rejected.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

SKIPPED_NOTE = "Skipped excluded document"

_RUN_RE = re.compile(r"\d+(?:[ -]\d+)*")
_GROUP_RE = re.compile(r"\d+")
_CVV_RE = re.compile(
    r"\b(cvv2?|cvc2?|csc|cid|card verification(?: value| code)?|security code)\b"
    r"([^\d\n]{0,12})(\d{3,4})\b",
    re.IGNORECASE,
)
_LAST4_HINT_RE = re.compile(
    r"(?:ending(?: in)?|ends(?: in)?|last (?:4|four)(?: digits)?(?: of card)?|\*{2,}|x{2,}|•{2,})"
    r"[\s:#-]*(\d{4})\b",
    re.IGNORECASE,
)

_IDENTIFIER_CONTEXT = re.compile(
    r"(order|tracking|confirmation|invoice|shipment|shipping|reference|\bref\b|receipt|"
    r"transaction|serial|sku|barcode)",
    re.IGNORECASE,
)
_CARD_CONTEXT = re.compile(
    r"(card|visa|mastercard|master card|amex|american express|discover|payment|paid|"
    r"credit|debit|\bpan\b)",
    re.IGNORECASE,
)

_REJECT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("ssn", re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")),
    (
        "account_number",
        re.compile(
            r"\b(?:bank\s+)?(?:account|acct)\.?\s*(?:number|num|no\.?|#)\s*[:#]?\s*[\dxX*][\dxX* -]{5,}",
            re.IGNORECASE,
        ),
    ),
    ("routing_number", re.compile(r"\brouting\b[^\d\n]{0,20}\d{9}\b", re.IGNORECASE)),
    (
        "credentials",
        re.compile(r"\b(?:password|passcode|passwd|pwd)\s*(?:is\s*)?[:=]\s*\S+", re.IGNORECASE),
    ),
    (
        "two_factor_code",
        re.compile(
            r"\b(?:verification|authentication|authorization|one[- ]time|login|sign[- ]?in|2fa|mfa)"
            r"\s+(?:code|passcode|pin|password)\b|\botp\b|\b2fa\b",
            re.IGNORECASE,
        ),
    ),
]

_REJECT_PHRASES: list[tuple[str, tuple[str, ...]]] = [
    (
        "bank_or_brokerage_statement",
        (
            "bank statement",
            "account statement",
            "brokerage statement",
            "brokerage account",
            "statement of account",
            "iban",
            "aba number",
        ),
    ),
    (
        "government_id",
        (
            "driver's license",
            "drivers license",
            "driver license",
            "driver’s license",
            "passport number",
            "social security",
            "national id",
            "state id number",
        ),
    ),
    (
        "medical_record",
        (
            "medical record",
            "patient name",
            "patient id",
            "diagnosis",
            "lab results",
            "discharge summary",
            "medical record number",
        ),
    ),
]
_BALANCE_PAIR = ("beginning balance", "ending balance")


@dataclass
class GateResult:
    rejected: bool
    text: str
    reasons: list[str] = field(default_factory=list)
    masked: list[str] = field(default_factory=list)
    card_last4: str | None = None
    card_network: str | None = None


def luhn_valid(digits: str) -> bool:
    if not digits.isdigit():
        return False
    total = 0
    for index, char in enumerate(reversed(digits)):
        n = int(char)
        if index % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def detect_network(digits: str) -> str | None:
    if digits.startswith("4"):
        return "visa"
    if digits[:2] in {"34", "37"}:
        return "amex"
    if digits[:2] in {"51", "52", "53", "54", "55"} or (
        len(digits) >= 4 and 2221 <= int(digits[:4]) <= 2720
    ):
        return "mastercard"
    if digits.startswith(("6011", "65")) or digits[:3] in {"644", "645", "646", "647", "648", "649"}:
        return "discover"
    return None


def _has_phrase(lowered: str, phrase: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", lowered) is not None


def _classify(lowered: str) -> list[str]:
    reasons: list[str] = []
    for reason, phrases in _REJECT_PHRASES:
        if any(_has_phrase(lowered, phrase) for phrase in phrases):
            reasons.append(reason)
    if all(_has_phrase(lowered, phrase) for phrase in _BALANCE_PAIR):
        reasons.append("bank_or_brokerage_statement")
    if re.search(r"\bssn\b", lowered):
        reasons.append("ssn")
    return reasons


def apply_gate(text: str) -> GateResult:
    """Return a masked copy of `text`, or a rejected result with no text retained."""
    reasons = _classify(text.lower())
    for reason, pattern in _REJECT_PATTERNS:
        if pattern.search(text):
            reasons.append(reason)
    if reasons:
        return GateResult(rejected=True, text="", reasons=sorted(set(reasons)))

    masked: list[str] = []
    last4: str | None = None
    network: str | None = None

    def mask_cvv(match: re.Match[str]) -> str:
        masked.append("cvv")
        return f"{match.group(1)}{match.group(2)}[CVV removed]"

    work = _CVV_RE.sub(mask_cvv, text)

    pieces: list[str] = []
    cursor = 0
    for run in _RUN_RE.finditer(work):
        groups = list(_GROUP_RE.finditer(run.group(0)))
        base = run.start()
        i = 0
        while i < len(groups):
            window = None
            for j in range(len(groups) - 1, i - 1, -1):
                digits = "".join(g.group(0) for g in groups[i : j + 1])
                if 13 <= len(digits) <= 19 and luhn_valid(digits):
                    window = (j, digits)
                    break
            if window is None:
                i += 1
                continue
            j, digits = window
            start = base + groups[i].start()
            end = base + groups[j].end()
            context = work[max(0, start - 25) : start]
            if _IDENTIFIER_CONTEXT.search(context) and not _CARD_CONTEXT.search(context):
                break
            masked.append("card_number")
            last4 = digits[-4:]
            network = detect_network(digits)
            pieces.append(work[cursor:start])
            pieces.append(f"[CARD ending {last4}]")
            cursor = end
            i = j + 1
    pieces.append(work[cursor:])
    work = "".join(pieces)

    if last4 is None:
        hint = _LAST4_HINT_RE.search(work)
        if hint:
            last4 = hint.group(1)

    return GateResult(
        rejected=False,
        text=work,
        masked=masked,
        card_last4=last4,
        card_network=network,
    )
