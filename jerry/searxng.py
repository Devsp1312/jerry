"""SearXNG-backed warranty lookup.

Strictly read-only: one GET to `{base}/search?format=json` per lookup, against a SearXNG
instance on this machine or the tailnet. The query is the allowlisted
"{brand} {model} {product} warranty length" shape and is re-checked here before sending, so
even a caller bug cannot push personal details into a request. Nothing is ever posted,
clicked, submitted or followed.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

from .config import Settings, validate_searxng_url
from .enrichment import NullWarrantyLookup, WarrantyLookup, WarrantyLookupResult
from .privacy import apply_gate
from .warranty_text import extract_warranty_durations

QUERY_SUFFIX = " warranty length"
_QUERY_RE = re.compile(r"[A-Za-z0-9 .+/&'-]{1,300}")
MAX_RESPONSE_BYTES = 2_000_000
MAX_RESULTS = 10
MAX_URL_LENGTH = 2000
_STOP_TOKENS = {"and", "the", "for", "with", "of", "inch", "in"}


class SearxngError(RuntimeError):
    """The SearXNG instance was unreachable or answered unexpectedly."""


class UnsafeQuery(ValueError):
    """The query is not the allowlisted warranty-length shape."""


def check_query(query: str) -> str:
    """Return the query unchanged if it is the allowlisted shape, else raise UnsafeQuery."""
    if not query.endswith(QUERY_SUFFIX):
        raise UnsafeQuery("query is not a warranty-length query")
    body = query[: -len(QUERY_SUFFIX)]
    if not body.strip() or body != body.strip() or "  " in body:
        raise UnsafeQuery("query body is malformed")
    if _QUERY_RE.fullmatch(body) is None or "@" in body:
        raise UnsafeQuery("query contains characters outside the allowlist")
    if re.search(r"\d{9,}", body.replace(" ", "")) or apply_gate(body).rejected:
        raise UnsafeQuery("query looks like an identifier or excluded data")
    return query


def _tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in _STOP_TOKENS]


@dataclass(frozen=True)
class _Vote:
    months: int
    url: str
    host: str
    rank: int
    strong: bool
    first_party: bool


def _safe_url(url: object) -> str | None:
    if not isinstance(url, str) or len(url) > MAX_URL_LENGTH:
        return None
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    return url


def _collect_votes(results: list[object], query_tokens: list[str]) -> tuple[list[_Vote], int]:
    """Return per-result warranty votes plus the number of relevant results that were ambiguous."""
    brand = query_tokens[0]
    votes: list[_Vote] = []
    ambiguous = 0
    for rank, result in enumerate(results[:MAX_RESULTS]):
        if not isinstance(result, dict):
            continue
        url = _safe_url(result.get("url"))
        if url is None:
            continue
        title = result.get("title") if isinstance(result.get("title"), str) else ""
        content = result.get("content") if isinstance(result.get("content"), str) else ""
        host = (urlparse(url).hostname or "").lower()
        haystack = set(_tokens(f"{title} {content} {host}"))
        if brand not in haystack and not any(brand in part for part in host.split(".")):
            continue
        durations = extract_warranty_durations(f"{title}. {content}")
        if not durations:
            continue
        if len(durations) > 1:
            ambiguous += 1
            continue
        coverage = sum(1 for t in query_tokens if t in haystack) / len(query_tokens)
        votes.append(
            _Vote(
                months=durations[0],
                url=url,
                host=host,
                rank=rank,
                strong=coverage >= 0.75,
                first_party=any(brand in part for part in host.split(".")),
            )
        )
    return votes, ambiguous


def parse_results(payload: object, query: str) -> WarrantyLookupResult | None:
    """Pick a warranty length from a SearXNG JSON payload, or None when nothing is clear.

    Only results that mention the brand count. Confidence:
    - high: two or more different sites agree (one matching the model), or a matching
      first-party page, and nothing contradicts them;
    - medium: one matching page and nothing contradicts it, or a clear majority;
    - low: a single weak match, a tie, or contradicting results. Low results are never
      stored by the pipeline; Dev gets an Inbox question instead.
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        return None
    query_tokens = _tokens(query[: -len(QUERY_SUFFIX)] if query.endswith(QUERY_SUFFIX) else query)
    if not query_tokens:
        return None
    votes, ambiguous = _collect_votes(payload["results"], query_tokens)
    if not votes:
        return None

    by_months: dict[int, list[_Vote]] = {}
    for vote in votes:
        by_months.setdefault(vote.months, []).append(vote)

    def support(group: list[_Vote]) -> tuple[int, int, int]:
        return (
            len({v.host for v in group}),
            sum(1 for v in group if v.strong),
            -min(v.rank for v in group),
        )

    ranked = sorted(by_months.items(), key=lambda kv: support(kv[1]), reverse=True)
    months, winners = ranked[0]
    rivals = [group for m, group in ranked[1:]]
    tied = bool(rivals) and support(rivals[0])[:2] == support(winners)[:2]
    contested = bool(rivals) or ambiguous > 0
    sites = len({v.host for v in winners})
    strong = any(v.strong for v in winners)
    first_party = any(v.strong and v.first_party for v in winners)

    if tied:
        confidence = "low"
    elif not contested and ((sites >= 2 and strong) or first_party):
        confidence = "high"
    elif strong and (not contested or sites > sum(len({v.host for v in g}) for g in rivals)):
        confidence = "medium"
    else:
        confidence = "low"

    best = max(winners, key=lambda v: (v.strong, v.first_party, -v.rank))
    return WarrantyLookupResult(months, best.url, confidence)


class SearxngWarrantyLookup:
    """`WarrantyLookup` backed by a private SearXNG instance's JSON API."""

    def __init__(self, base_url: str, timeout_s: float = 10.0) -> None:
        self._base_url = validate_searxng_url(base_url)
        self._timeout_s = timeout_s

    def lookup(self, query: str) -> WarrantyLookupResult | None:
        check_query(query)
        payload = self._get_json(query)
        return parse_results(payload, query)

    def _get_json(self, query: str) -> object:
        params = {"q": query, "format": "json", "categories": "general", "language": "en"}
        url = f"{self._base_url}/search"
        body = bytearray()
        try:
            # No redirects and no proxy env vars: the query only ever goes to the configured host.
            with httpx.Client(
                timeout=self._timeout_s, follow_redirects=False, trust_env=False
            ) as client:
                with client.stream(
                    "GET", url, params=params, headers={"Accept": "application/json"}
                ) as response:
                    if response.status_code != 200:
                        raise SearxngError(f"SearXNG answered HTTP {response.status_code}")
                    for chunk in response.iter_bytes():
                        body.extend(chunk)
                        if len(body) > MAX_RESPONSE_BYTES:
                            raise SearxngError("SearXNG response is too large")
        except httpx.HTTPError as exc:
            raise SearxngError(f"SearXNG request failed: {type(exc).__name__}") from exc
        try:
            return json.loads(bytes(body))
        except ValueError as exc:
            raise SearxngError("SearXNG did not return JSON (is the json format enabled?)") from exc


def build_warranty_lookup(settings: Settings) -> WarrantyLookup:
    """SearXNG when JERRY_SEARXNG_URL is set, otherwise the do-nothing backend."""
    if not settings.searxng_url:
        return NullWarrantyLookup()
    return SearxngWarrantyLookup(settings.searxng_url, settings.searxng_timeout_s)
