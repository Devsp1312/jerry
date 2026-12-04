"""Inbox question generation for missing or low-confidence fields."""

from __future__ import annotations

from dataclasses import dataclass

from .enrichment import WarrantyLookupResult
from .extraction import NormalizedRecord

REQUIRED_FIELDS = ("merchant", "occurred_date", "total")


@dataclass(frozen=True)
class QuestionSpec:
    field_path: str
    prompt: str
    suggested_value: str | None = None


def describe(record: NormalizedRecord) -> str:
    if record.merchant:
        return f"the {record.merchant} purchase"
    if record.items:
        return f"the {record.items[0].name} purchase"
    return "this purchase"


def _value_text(record: NormalizedRecord, field_path: str) -> str | None:
    value = getattr(record, field_path)
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def build_questions(record: NormalizedRecord, confidence_threshold: float) -> list[QuestionSpec]:
    subject = describe(record)
    questions: list[QuestionSpec] = []
    low_confidence = record.confidence < confidence_threshold

    missing_prompts = {
        "merchant": "Which store or company was this from?",
        "occurred_date": f"What date was {subject}?",
        "total": f"How much was {subject}?",
    }
    if record.unresolved_date_text:
        missing_prompts["occurred_date"] = (
            f"What date was {subject}? I couldn't work out \"{record.unresolved_date_text}\"."
        )
    elif "implausible_date" in record.warnings:
        missing_prompts["occurred_date"] = (
            f"What date was {subject}? The date I read didn't look right."
        )

    confirm_labels = {"merchant": "store", "occurred_date": "date", "total": "total"}
    for field_path in REQUIRED_FIELDS:
        suggested = _value_text(record, field_path)
        if suggested is None:
            questions.append(QuestionSpec(field_path, missing_prompts[field_path]))
        elif low_confidence:
            questions.append(
                QuestionSpec(
                    field_path,
                    f"I wasn't sure about the {confirm_labels[field_path]} for {subject}. "
                    f"Is {suggested} right?",
                    suggested,
                )
            )
    currency_prompt = _currency_prompt(record, subject)
    if currency_prompt:
        questions.append(QuestionSpec("currency", currency_prompt, record.currency))
    return questions


def _currency_prompt(record: NormalizedRecord, subject: str) -> str | None:
    used = f"I used {record.currency} for now."
    if "currency_unsupported" in record.warnings:
        return f"Jerry only handles USD and INR, and {subject} used another currency. Is it USD or INR? {used}"
    if "currency_ambiguous" in record.warnings:
        return f"I saw both $ and \u20b9 for {subject}. Is the currency USD or INR? {used}"
    if "currency_unknown" in record.warnings:
        return f"I couldn't tell the currency for {subject}. Is it USD or INR? {used}"
    return None


def warranty_question(item: dict, found: WarrantyLookupResult | None = None) -> QuestionSpec:
    """Ask Dev for a warranty length instead of guessing one.

    `found` is a low-confidence web hint; it is offered as a suggestion, never stored.
    """
    label = " ".join(p for p in (item.get("brand"), item.get("model") or item.get("name")) if p)
    if found is None:
        return QuestionSpec(
            "warranty_months",
            f"I couldn't find how long the warranty on {label} lasts. "
            "How long is it (for example \"2 years\")?",
        )
    source = f" ({found.source_url})" if found.source_url else ""
    return QuestionSpec(
        "warranty_months",
        f"I found a possible warranty of {found.duration_months} months for {label}{source} "
        "but wasn't sure it applies. Is that right?",
        str(found.duration_months),
    )
