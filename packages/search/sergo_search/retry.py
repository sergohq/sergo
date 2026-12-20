"""Retry rules for remote API calls, shared by the openai embedder and the cohere reranker.

Only 429, 500, 502, 503, 504 and connection errors are retried. Any other response would come
back the same, so it is raised at once. The wait is the server's Retry-After when it sends one,
otherwise it doubles on each attempt.
"""

import asyncio
import logging
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx

log = logging.getLogger(__name__)

RETRIES = 6
RETRY_STATUS = {429, 500, 502, 503, 504}
# The longest single wait, even when Retry-After is long (a daily quota) or is an HTTP-date from
# a skewed clock. After it the request is sent again, and if the server still refuses, the call
# fails once RETRIES is used up
MAX_WAIT = 60.0


def wait_seconds(retry_after: str | None, attempt: int) -> float:
    """Returns the seconds to wait before the next attempt, capped at MAX_WAIT.

    retry_after is the Retry-After header of the response, or None when there is no response
    (a connection error). A missing or unreadable value gives 2 ** attempt seconds.
    """
    wait = _retry_after_seconds(retry_after)
    return min(MAX_WAIT, float(2**attempt) if wait is None else wait)


def _retry_after_seconds(value: str | None) -> float | None:
    """Reads a Retry-After value. Returns None when it is missing or unreadable.

    RFC 9110 allows both seconds and an HTTP-date, and gateways differ in which one they send,
    so both are read.
    """
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    # A -0000 zone parses to a naive datetime. An HTTP-date is always GMT
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - datetime.now(UTC)).total_seconds())


async def request(http: httpx.AsyncClient, method: str, url: str, **kw) -> httpx.Response:
    """Sends a request, waiting and resending on a retryable failure, up to RETRIES attempts.

    If the last attempt fails too, its error is raised as it is.
    """
    for attempt in range(RETRIES):
        try:
            r = await http.request(method, url, **kw)
        except httpx.TransportError as err:
            if attempt == RETRIES - 1:
                raise
            wait = wait_seconds(None, attempt)
            log.warning("%s %s: %s, retrying in %.0fs", method, url, err, wait)
        else:
            if r.status_code not in RETRY_STATUS or attempt == RETRIES - 1:
                r.raise_for_status()
                return r
            wait = wait_seconds(r.headers.get("retry-after"), attempt)
            log.warning("%s %s: %d, retrying in %.0fs", method, url, r.status_code, wait)
        await asyncio.sleep(wait)
    raise AssertionError("unreachable")
