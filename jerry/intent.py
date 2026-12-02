"""Cheap, deterministic triage of submitted text before the local model is asked anything.

Greetings, small talk and questions are not purchases. Catching them here means they get a
friendly reply instantly, never reach the extractor, and never create a record.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

GREETING_REPLY = (
    "Hi! Send me a receipt, an order email or a quick note about a purchase and I'll file it. "
    "To ask about things I've already stored, use Ask."
)
NOTHING_REPLY = (
    "I couldn't find a purchase in that, so nothing was saved. "
    "Try the store, what you bought and the price, for example "
    "\"oil change at Jiffy Lube yesterday $89\"."
)
QUESTION_NOTE = "That looks like a question, not something to record, so nothing was saved."

_SMALL_TALK = (
    r"hi|hii+|hello|hey+|heya|hiya|yo|howdy|sup|hola|greetings|"
    r"good\s+(?:morning|afternoon|evening|night)|gm|"
    r"thanks?|thank\s+you|thx|ty|cheers|ok|okay|k|kk|cool|nice|great|awesome|got\s+it|"
    r"yes|yeah|yep|no|nope|nah|maybe|sure|lol|haha|hmm+|um+|"
    r"test|testing|ping|hello\s+world|bye|goodbye|see\s+you|later|night|"
    r"help|menu|start|stop|cancel|undo|"
    r"how\s+are\s+you|how'?s\s+it\s+going|what'?s\s+up|who\s+are\s+you|what\s+can\s+you\s+do|"
    r"are\s+you\s+there|you\s+there|anyone\s+there"
)
_SMALL_TALK_RE = re.compile(
    rf"^(?:{_SMALL_TALK})(?:\s+(?:there|jerry|again|everyone|friend|buddy))?$"
)
_QUESTION_START_RE = re.compile(
    r"^(?:when|what|what's|whats|where|which|who|why|how|"
    r"do\s+(?:i|my)|did\s+i|have\s+i|am\s+i|can\s+i|could\s+i|should\s+i|"
    r"does\s+my|is\s+my|are\s+my|is\s+there|are\s+there|can\s+you|could\s+you|"
    r"show\s+me|tell\s+me|list\s+my|find\s+my|remind\s+me)\b"
)
_AMOUNT_RE = re.compile(r"[$€£¥]\s?\d|\b\d+[.,]\d{2}\b|\b\d+\s?(?:usd|eur|gbp|dollars?|bucks)\b")


@dataclass(frozen=True)
class Intent:
    kind: str  # "record" | "greeting" | "question" | "empty"
    reply: str | None = None


def _simplify(text: str) -> str:
    lowered = text.lower().replace("\u2019", "'")
    stripped = re.sub(r"[^\w\s']", " ", lowered)
    return re.sub(r"\s+", " ", stripped).strip()


def classify(text: str) -> Intent:
    """Return `record` unless the text is clearly not a purchase."""
    raw = text.strip()
    if not raw or not re.search(r"[A-Za-z0-9]", raw):
        return Intent("empty", GREETING_REPLY)

    simple = _simplify(raw)
    if _SMALL_TALK_RE.match(simple):
        return Intent("greeting", GREETING_REPLY)

    one_line = "\n" not in raw and len(raw) <= 300
    if one_line and not _AMOUNT_RE.search(raw):
        if raw.endswith("?") or _QUESTION_START_RE.match(simple):
            return Intent("question", QUESTION_NOTE)
    return Intent("record")
