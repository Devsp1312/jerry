from __future__ import annotations

import pytest

from jerry.config import ConfigError, Settings, validate_searxng_url
from jerry.enrichment import NullWarrantyLookup, WarrantyLookupResult
from jerry.searxng import (
    SearxngError,
    SearxngWarrantyLookup,
    UnsafeQuery,
    build_warranty_lookup,
    check_query,
    parse_results,
)

from .fake_searxng import FakeSearxng

QUERY = "Sony X80K 55 inch 4K TV warranty length"


def hit(url, title, content):
    return {"url": url, "title": title, "content": content}


SONY_PAGE = hit(
    "https://www.sony.com/electronics/support/x80k",
    "Sony X80K 55 inch 4K TV support",
    "The Sony X80K 55 inch 4K TV is covered by a 1 year limited warranty.",
)
REVIEW_PAGE = hit(
    "https://reviews.example.org/sony-x80k",
    "Sony X80K 55 inch 4K TV review",
    "Sony backs the X80K 55 inch 4K TV with a one year warranty in the US.",
)


@pytest.fixture
def server():
    with FakeSearxng() as fake:
        yield fake


# --- configuration -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8888",
        "http://localhost:8888/",
        "http://[::1]:8888",
        "http://100.64.0.1:8888",
        "http://100.127.255.254",
        "http://100.101.102.103:8888",
        "https://macbook.tail1234.ts.net",
        "https://MacBook.Tail1234.TS.NET:8443/",
    ],
)
def test_private_searxng_urls_are_accepted(url):
    assert validate_searxng_url(url) == url.rstrip("/")
    assert Settings.from_env({"JERRY_SEARXNG_URL": url}).searxng_url == url.rstrip("/")


@pytest.mark.parametrize(
    "url",
    [
        "https://searx.example.com",
        "http://8.8.8.8:8888",
        "http://100.63.255.255",
        "http://100.128.0.1",
        "http://192.168.1.10:8888",
        "http://10.0.0.5",
        "http://0.0.0.0:8888",
        "http://ts.net",
        "http://evil-ts.net",
        "http://foo.ts.net.evil.com",
        "http://evil.com#.ts.net",
        "http://127.0.0.1@evil.com",
        "http://user:pw@127.0.0.1:8888",
        "http://127.0.0.1:8888/?q=1",
        "ftp://127.0.0.1",
        "127.0.0.1:8888",
        "http://127.0.0.1:notaport",
        "http://",
    ],
)
def test_public_or_malformed_searxng_urls_are_rejected(url):
    with pytest.raises(ConfigError):
        validate_searxng_url(url)
    with pytest.raises(ConfigError):
        Settings.from_env({"JERRY_SEARXNG_URL": url})


def test_lookup_is_off_when_url_unset():
    settings = Settings.from_env({})
    assert settings.searxng_url is None and settings.web_lookup_enabled is False
    assert isinstance(build_warranty_lookup(settings), NullWarrantyLookup)


def test_url_enables_lookup_unless_explicitly_disabled():
    env = {"JERRY_SEARXNG_URL": "http://127.0.0.1:8888"}
    settings = Settings.from_env(env)
    assert settings.web_lookup_enabled is True
    assert isinstance(build_warranty_lookup(settings), SearxngWarrantyLookup)
    assert Settings.from_env({**env, "JERRY_WEB_LOOKUP_ENABLED": "0"}).web_lookup_enabled is False
    assert Settings.from_env({"JERRY_WEB_LOOKUP_ENABLED": "1"}).searxng_url is None


def test_timeout_must_be_positive():
    with pytest.raises(ConfigError):
        Settings.from_env({"JERRY_SEARXNG_TIMEOUT_S": "0"})


def test_client_revalidates_its_base_url():
    with pytest.raises(ConfigError):
        SearxngWarrantyLookup("https://searx.example.com")


# --- query allowlist ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "query",
    [
        "Sony X80K TV warranty length",
        "Bose QuietComfort 45 headphones warranty length",
        "B&O Beoplay H95 warranty length",
    ],
)
def test_allowlisted_queries_pass(query):
    assert check_query(query) == query


@pytest.mark.parametrize(
    "query",
    [
        "Sony X80K TV",
        "warranty length",
        " warranty length",
        "Sony X80K TV warranty length please",
        "jane@example.com TV warranty length",
        "Sony TV order 1234567890123 warranty length",
        "Sony TV 4111 1111 1111 1111 warranty length",
        "Sony TV password: hunter2 warranty length",
        "Sony TV (Best Buy) warranty length",
        "Sony  TV warranty length",
        "Sony TV\nwarranty length",
        "Sony TV https://x.test warranty length",
    ],
)
def test_other_queries_never_leave_the_machine(query, server):
    lookup = SearxngWarrantyLookup(server.url)
    with pytest.raises(UnsafeQuery):
        lookup.lookup(query)
    assert server.requests == []


# --- HTTP behaviour -----------------------------------------------------------------------


def test_sends_one_read_only_get_with_json_format(server):
    server.set_results([SONY_PAGE])
    SearxngWarrantyLookup(server.url).lookup(QUERY)
    assert len(server.requests) == 1
    method, path, params = server.requests[0]
    assert (method, path) == ("GET", "/search")
    assert params["q"] == [QUERY] and params["format"] == ["json"]


def test_base_url_path_prefix_is_kept(server):
    server.set_results([])
    SearxngWarrantyLookup(server.url + "/").lookup(QUERY)
    assert server.requests[0][1] == "/search"


def test_nothing_found_returns_none(server):
    assert SearxngWarrantyLookup(server.url).lookup(QUERY) is None
    server.set_results([hit("https://example.com/a", "Sony deals", "Buy Sony TVs today")])
    assert SearxngWarrantyLookup(server.url).lookup(QUERY) is None


@pytest.mark.parametrize("status", [403, 429, 500])
def test_http_errors_raise(server, status):
    server.status = status
    with pytest.raises(SearxngError):
        SearxngWarrantyLookup(server.url).lookup(QUERY)


def test_non_json_response_raises(server):
    server.body = b"<html>json format disabled</html>"
    with pytest.raises(SearxngError):
        SearxngWarrantyLookup(server.url).lookup(QUERY)


def test_oversized_response_raises(server):
    server.body = b" " * 2_500_000
    with pytest.raises(SearxngError):
        SearxngWarrantyLookup(server.url).lookup(QUERY)


def test_connection_failure_raises():
    with FakeSearxng() as fake:
        url = fake.url
    with pytest.raises(SearxngError):
        SearxngWarrantyLookup(url, timeout_s=1).lookup(QUERY)


def test_redirects_are_not_followed():
    with FakeSearxng() as elsewhere, FakeSearxng() as server:
        server.redirect_to = elsewhere.url + "/search"
        with pytest.raises(SearxngError):
            SearxngWarrantyLookup(server.url).lookup(QUERY)
        assert elsewhere.requests == []


def test_proxy_environment_is_ignored(server, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:9")
    server.set_results([SONY_PAGE])
    assert SearxngWarrantyLookup(server.url).lookup(QUERY) is not None


# --- result parsing and confidence ----------------------------------------------------------


def parse(results, query=QUERY):
    return parse_results({"results": results}, query)


def test_first_party_match_is_high_confidence_with_source_url():
    result = parse([SONY_PAGE])
    assert result == WarrantyLookupResult(12, SONY_PAGE["url"], "high")


def test_two_sites_agreeing_is_high_confidence():
    review = dict(REVIEW_PAGE, url="https://reviews.example.org/x80k")
    other = hit("https://shop.example.net/p", "Sony X80K 55 inch 4K TV", "1 year warranty included")
    result = parse([review, other])
    assert result is not None and result.confidence == "high" and result.duration_months == 12


def test_single_third_party_match_is_medium_confidence():
    result = parse([REVIEW_PAGE])
    assert result == WarrantyLookupResult(12, REVIEW_PAGE["url"], "medium")


def test_weak_match_is_low_confidence():
    vague = hit("https://blog.example.org/tv", "Sony TVs", "Sony offers a 2 year warranty on select models")
    result = parse([vague])
    assert result is not None and result.confidence == "low" and result.duration_months == 24


def test_conflicting_results_are_never_high_confidence():
    conflicting = dict(REVIEW_PAGE, content="Sony X80K 55 inch 4K TV: 3 year warranty if registered")
    result = parse([SONY_PAGE, conflicting])
    assert result is not None and result.confidence != "high"


def test_tied_conflict_is_low_confidence():
    a = hit("https://a.example.org/p", "Sony X80K 55 inch 4K TV", "1 year warranty")
    b = hit("https://b.example.org/p", "Sony X80K 55 inch 4K TV", "3 year warranty")
    result = parse([a, b])
    assert result is not None and result.confidence == "low"


def test_majority_beats_a_single_dissent():
    a = hit("https://a.example.org/p", "Sony X80K 55 inch 4K TV", "1 year warranty")
    b = hit("https://b.example.org/p", "Sony X80K 55 inch 4K TV", "1 year warranty")
    c = hit("https://c.example.org/p", "Sony X80K 55 inch 4K TV", "3 year warranty")
    result = parse([c, a, b])
    assert result is not None and result.duration_months == 12 and result.confidence == "medium"


def test_results_for_other_brands_are_ignored():
    other = hit("https://www.lg.com/tv", "LG OLED 55 inch 4K TV", "5 year warranty on panel")
    assert parse([other]) is None


def test_internally_ambiguous_result_makes_no_clear_claim():
    mixed = hit(
        "https://www.sony.com/x80k",
        "Sony X80K 55 inch 4K TV",
        "1 year warranty on the TV; 5 year warranty on the panel",
    )
    assert parse([mixed]) is None


def test_junk_payloads_return_none():
    for payload in (None, [], {}, {"results": None}, {"results": ["x", 3, None, {}]}):
        assert parse_results(payload, QUERY) is None
    bad_url = hit("javascript:alert(1)", "Sony X80K 55 inch 4K TV", "1 year warranty")
    assert parse([bad_url]) is None


def test_only_http_source_urls_are_returned():
    page = hit("ftp://sony.com/x", "Sony X80K 55 inch 4K TV", "1 year warranty")
    assert parse([page]) is None
