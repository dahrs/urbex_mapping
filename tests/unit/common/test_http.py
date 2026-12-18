from __future__ import annotations

import pytest

from urbex_mapping.common.http import BACKOFF_BASE_S, MAX_ATTEMPTS, HttpResponse, PoliteFetcher

UA = "urbex_mapping/0.1 (test)"
ROBOTS = "https://example.org/robots.txt"


class FakeTransport:
    """Scripted transport: each URL maps to a queue of responses (or exceptions); time only moves via sleep."""

    def __init__(self, script: dict[str, list[HttpResponse | OSError]]) -> None:
        self.script = script
        self.calls: list[str] = []
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self, url: str, user_agent: str, timeout_s: float) -> HttpResponse:
        self.calls.append(url)
        outcome = self.script[url].pop(0) if len(self.script[url]) > 1 else self.script[url][0]
        if isinstance(outcome, OSError):
            raise outcome
        return outcome

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _ok(url: str, body: bytes = b"ok") -> HttpResponse:
    return HttpResponse(url, 200, "text/plain", body)


def _status(url: str, status: int) -> HttpResponse:
    return HttpResponse(url, status, "text/html", b"")


def _fetcher(transport: FakeTransport, min_interval_s: float = 1.0) -> PoliteFetcher:
    return PoliteFetcher(UA, min_interval_s, 5.0, transport=transport, clock=transport.clock, sleep=transport.sleep)


def test_polite_fetcher_refuses_url_disallowed_by_robots() -> None:
    page = "https://example.org/private/map.png"
    transport = FakeTransport({ROBOTS: [_ok(ROBOTS, b"User-agent: *\nDisallow: /private/")], page: [_ok(page)]})
    with pytest.raises(PermissionError):
        _fetcher(transport).get(page)
    assert page not in transport.calls


def test_polite_fetcher_without_robots_skips_the_check_but_keeps_the_interval() -> None:
    first, second = "https://example.org/api/a", "https://example.org/api/b"
    transport = FakeTransport({first: [_ok(first)], second: [_ok(second)]})
    fetcher = PoliteFetcher(
        UA, 2.0, 5.0, transport=transport, clock=transport.clock, sleep=transport.sleep, obey_robots=False
    )
    assert fetcher.get(first).status == fetcher.get(second).status == 200
    assert transport.calls == [first, second]  # robots.txt never requested
    assert transport.sleeps == [2.0]


def test_polite_fetcher_allows_everything_when_robots_is_missing() -> None:
    page = "https://example.org/map.png"
    transport = FakeTransport({ROBOTS: [_status(ROBOTS, 404)], page: [_ok(page)]})
    assert _fetcher(transport).get(page).status == 200


def test_polite_fetcher_denies_everything_when_robots_is_forbidden() -> None:
    page = "https://example.org/map.png"
    transport = FakeTransport({ROBOTS: [_status(ROBOTS, 403)], page: [_ok(page)]})
    with pytest.raises(PermissionError):
        _fetcher(transport).get(page)


def test_polite_fetcher_waits_the_crawl_delay_between_requests_to_a_host() -> None:
    a, b = "https://example.org/a", "https://example.org/b"
    transport = FakeTransport({ROBOTS: [_ok(ROBOTS, b"User-agent: *\nCrawl-delay: 3")], a: [_ok(a)], b: [_ok(b)]})
    fetcher = _fetcher(transport, min_interval_s=1.0)
    fetcher.get(a)
    fetcher.get(b)
    # robots.txt is parsed before `a` is requested, so both a and b wait the (longer) crawl delay.
    assert transport.sleeps == [3.0, 3.0]


def test_polite_fetcher_returns_404_instead_of_raising() -> None:
    page = "https://example.org/missing.png"
    transport = FakeTransport({ROBOTS: [_status(ROBOTS, 404)], page: [_status(page, 404)]})
    assert _fetcher(transport).get(page).status == 404


def test_polite_fetcher_retries_transient_failures_with_backoff() -> None:
    page = "https://example.org/map.png"
    transport = FakeTransport({ROBOTS: [_status(ROBOTS, 404)], page: [_status(page, 503), OSError("reset"), _ok(page)]})
    assert _fetcher(transport, min_interval_s=0.0).get(page).status == 200
    assert transport.sleeps == [BACKOFF_BASE_S, BACKOFF_BASE_S * 2]


def test_polite_fetcher_gives_up_after_max_attempts() -> None:
    page = "https://example.org/map.png"
    transport = FakeTransport({ROBOTS: [_status(ROBOTS, 404)], page: [_status(page, 503)]})
    with pytest.raises(ConnectionError):
        _fetcher(transport, min_interval_s=0.0).get(page)
    assert transport.calls.count(page) == MAX_ATTEMPTS


def test_polite_fetcher_rejects_relative_url() -> None:
    with pytest.raises(ValueError):
        _fetcher(FakeTransport({})).get("/relative/path")


def test_http_response_expect_ok_raises_on_non_200() -> None:
    with pytest.raises(ConnectionError):
        _status("https://example.org/x", 404).expect_ok()
