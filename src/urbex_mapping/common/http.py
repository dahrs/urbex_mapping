"""Polite HTTP GET shared by every retrieval source (spec §1).

Every request is checked against the host's robots.txt (unless `obey_robots=False`, for an API whose
robots rule is aimed at crawlers and whose own usage policy is followed instead), spaced from the
previous request to the same host by max(min interval, the site's Crawl-delay), and retried with backoff on transient
failures. Non-2xx statuses are returned, not raised: for tile servers a 404 means "not covered".
"""

from __future__ import annotations

import logging
import time
import urllib.error
import urllib.request
import urllib.robotparser
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlsplit

from urbex_mapping.common.config import Settings

log = logging.getLogger(__name__)

RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
MAX_ATTEMPTS = 4
BACKOFF_BASE_S = 2.0


@dataclass(frozen=True)
class HttpResponse:
    url: str
    status: int
    content_type: str
    body: bytes

    def expect_ok(self) -> HttpResponse:
        if self.status != 200:
            raise ConnectionError(f"GET {self.url} returned HTTP {self.status}")
        return self


class Fetcher(Protocol):
    def get(self, url: str) -> HttpResponse: ...


Transport = Callable[[str, str, float], HttpResponse]
"""(url, user_agent, timeout_s) -> response. Raises OSError on network failure."""


def urllib_transport(url: str, user_agent: str, timeout_s: float) -> HttpResponse:
    request = urllib.request.Request(url, headers={"User-Agent": user_agent})
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            return HttpResponse(url, response.status, response.headers.get_content_type(), response.read())
    except urllib.error.HTTPError as err:
        return HttpResponse(url, err.code, err.headers.get_content_type(), err.read())


class PoliteFetcher:
    def __init__(
        self,
        user_agent: str,
        min_interval_s: float,
        timeout_s: float,
        *,
        transport: Transport = urllib_transport,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        obey_robots: bool = True,
    ) -> None:
        self._user_agent = user_agent
        self._min_interval_s = min_interval_s
        self._timeout_s = timeout_s
        self._transport = transport
        self._clock = clock
        self._sleep = sleep
        self._obey_robots = obey_robots
        self._robots: dict[str, urllib.robotparser.RobotFileParser] = {}
        self._last_request_at: dict[str, float] = {}

    def get(self, url: str) -> HttpResponse:
        """GET `url`. Raises PermissionError if robots.txt forbids it, ConnectionError if retries run out."""
        origin = _origin(url)
        if not self._obey_robots:
            return self._get_with_retries(url, origin, self._min_interval_s)
        robots = self._robots_for(origin)
        if not robots.can_fetch(self._user_agent, url):
            raise PermissionError(f"robots.txt of {origin} disallows {url}")
        crawl_delay = float(robots.crawl_delay(self._user_agent) or 0)
        return self._get_with_retries(url, origin, max(self._min_interval_s, crawl_delay))

    def _robots_for(self, origin: str) -> urllib.robotparser.RobotFileParser:
        if origin not in self._robots:
            parser = urllib.robotparser.RobotFileParser()
            response = self._get_with_retries(f"{origin}/robots.txt", origin, self._min_interval_s)
            # Same semantics as RobotFileParser.read(): auth errors deny everything, other errors allow.
            if response.status == 200:
                parser.parse(response.body.decode("utf-8", errors="replace").splitlines())
            elif response.status in (401, 403):
                parser.parse(["User-agent: *", "Disallow: /"])
            else:
                parser.parse([])
            # can_fetch() refuses everything until this timestamp is set.
            parser.modified()
            self._robots[origin] = parser
        return self._robots[origin]

    def _get_with_retries(self, url: str, origin: str, interval_s: float) -> HttpResponse:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            self._wait_turn(origin, interval_s)
            try:
                response = self._transport(url, self._user_agent, self._timeout_s)
            except OSError as err:
                if attempt == MAX_ATTEMPTS:
                    raise
                failure = f"{type(err).__name__}: {err}"
            else:
                if response.status not in RETRY_STATUSES:
                    log.debug("GET %s -> %d (%d bytes)", url, response.status, len(response.body))
                    return response
                failure = f"HTTP {response.status}"
                if attempt == MAX_ATTEMPTS:
                    raise ConnectionError(f"GET {url} still failing after {MAX_ATTEMPTS} attempts: {failure}")
            backoff_s = BACKOFF_BASE_S * 2 ** (attempt - 1)
            log.warning("GET %s failed (%s), retry %d/%d in %.0fs", url, failure, attempt, MAX_ATTEMPTS - 1, backoff_s)
            self._sleep(backoff_s)
        raise AssertionError("unreachable: the last attempt always returns or raises")

    def _wait_turn(self, origin: str, interval_s: float) -> None:
        last = self._last_request_at.get(origin)
        if last is not None:
            remaining = last + interval_s - self._clock()
            if remaining > 0:
                self._sleep(remaining)
        self._last_request_at[origin] = self._clock()


def build_fetcher(settings: Settings) -> PoliteFetcher:
    return PoliteFetcher(settings.user_agent, settings.http_min_interval_s, settings.http_timeout_s)


def _origin(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(f"not an absolute http(s) URL: {url!r}")
    return f"{parts.scheme}://{parts.netloc}"
