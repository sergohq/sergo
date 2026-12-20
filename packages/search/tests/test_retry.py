"""Checks the wait times of remote API retries."""

import asyncio
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest

from sergo_search import retry
from sergo_search.retry import MAX_WAIT, wait_seconds


def test_retry_after_in_seconds():
    assert wait_seconds("3", 0) == 3.0
    assert wait_seconds("0", 4) == 0.0


def test_retry_after_as_http_date():
    later = format_datetime(datetime.now(UTC) + timedelta(seconds=30), usegmt=True)
    assert 25 <= wait_seconds(later, 0) <= 30
    earlier = format_datetime(datetime.now(UTC) - timedelta(seconds=30), usegmt=True)
    assert wait_seconds(earlier, 0) == 0.0


def test_missing_or_unreadable_retry_after_backs_off():
    assert wait_seconds(None, 3) == 8.0
    assert wait_seconds("soon", 2) == 4.0


def test_long_retry_after_is_capped():
    assert wait_seconds("86400", 0) == MAX_WAIT
    tomorrow = format_datetime(datetime.now(UTC) + timedelta(days=1), usegmt=True)
    assert wait_seconds(tomorrow, 0) == MAX_WAIT
    assert wait_seconds(None, 10) == MAX_WAIT


def _waits(monkeypatch) -> list[float]:
    """Replaces the sleep between attempts with a recorder and returns what it records."""
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr(retry.asyncio, "sleep", sleep)
    return waits


def test_connection_error_backs_off_and_is_raised_after_the_last_attempt(monkeypatch):
    waits = _waits(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    with pytest.raises(httpx.ConnectError):
        asyncio.run(retry.request(http, "GET", "http://x/models"))
    assert waits == [1.0, 2.0, 4.0, 8.0, 16.0]


def test_retryable_status_follows_retry_after_and_other_statuses_are_raised_at_once(monkeypatch):
    waits = _waits(monkeypatch)
    statuses = [503, 429, 200, 400]

    def handler(request: httpx.Request) -> httpx.Response:
        status = statuses.pop(0)
        return httpx.Response(status, headers={"retry-after": "7"} if status == 429 else {})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    assert asyncio.run(retry.request(http, "GET", "http://x/models")).status_code == 200
    assert waits == [1.0, 7.0]
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(retry.request(http, "GET", "http://x/models"))
    assert waits == [1.0, 7.0]
