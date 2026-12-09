"""Shared HTTP client: browser-like headers, timeouts, retries with backoff, polite per-host delays."""

from __future__ import annotations

import logging
import random
import time
from urllib.parse import urlsplit

import httpx
from tenacity import (
    RetryCallState,
    retry,
    retry_if_exception,
    stop_after_attempt,
)

from .config import HttpSettings

log = logging.getLogger(__name__)

RETRY_STATUS = {429, 500, 502, 503, 504}


class HttpStatusError(Exception):
    def __init__(self, status: int, url: str, retry_after: float | None = None):
        super().__init__(f"HTTP {status} for {url}")
        self.status = status
        self.url = url
        self.retry_after = retry_after


def _retryable(exc: BaseException) -> bool:
    if isinstance(exc, HttpStatusError):
        return exc.status in RETRY_STATUS
    return isinstance(exc, (httpx.TransportError, httpx.TimeoutException))


def _wait(state: RetryCallState) -> float:
    exc = state.outcome.exception() if state.outcome else None
    if isinstance(exc, HttpStatusError) and exc.retry_after:
        return min(exc.retry_after, 60)
    return min(30.0, 2.0 ** state.attempt_number) + random.uniform(0, 1)


class Http:
    def __init__(self, settings: HttpSettings, transport: httpx.BaseTransport | None = None):
        self.settings = settings
        self.client = httpx.Client(
            transport=transport,
            timeout=settings.timeout_seconds,
            follow_redirects=True,
            headers={
                "User-Agent": settings.user_agent,
                "Accept-Language": "en-IN,en;q=0.9",
            },
        )
        self._last_hit: dict[str, float] = {}

    def polite_wait(self, url: str, min_gap: float) -> None:
        host = urlsplit(url).netloc
        gap = time.monotonic() - self._last_hit.get(host, 0.0)
        if gap < min_gap:
            time.sleep(min_gap - gap)
        self._last_hit[host] = time.monotonic()

    def request(self, method: str, url: str, *, delay: float = 0.0, **kwargs) -> httpx.Response:
        @retry(
            retry=retry_if_exception(_retryable),
            stop=stop_after_attempt(self.settings.max_retries),
            wait=_wait,
            reraise=True,
            before_sleep=lambda s: log.warning("retrying %s %s (attempt %d): %s", method, url,
                                               s.attempt_number, s.outcome.exception()),
        )
        def _do() -> httpx.Response:
            if delay:
                self.polite_wait(url, delay)
            resp = self.client.request(method, url, **kwargs)
            if resp.status_code >= 400:
                ra = resp.headers.get("Retry-After")
                raise HttpStatusError(resp.status_code, url, float(ra) if ra and ra.isdigit() else None)
            return resp

        return _do()

    def get(self, url: str, **kw) -> httpx.Response:
        return self.request("GET", url, **kw)

    def post(self, url: str, **kw) -> httpx.Response:
        return self.request("POST", url, **kw)

    def close(self) -> None:
        self.client.close()
