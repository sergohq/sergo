"""Rate limits: failed sign-ins, sign-ups, requests with a key, searches by people, uploads,
people search, and outgoing mail.

The counters live in this process's memory. The api is one process (serve.py), and the timers
for housekeeping, index sync and settling run inside it. Running several processes would need
those timers reworked first, and the counters would move to Postgres at the same time. With
several processes each would count separately, multiplying the limits, and a restart starts the
counters from zero.
"""

import math
import re
import time

from fastapi import Request

from . import config
from .errors import ApiError

_PERIOD = re.compile(r"^(\d+)/(\d*)([smh])$")
_UNIT = {"s": 1, "m": 60, "h": 3600}
# After this many spends, buckets that have refilled are dropped, so changing IPs and usernames
# do not grow the table without bound
_SWEEP_EVERY = 1000


def parse(name: str, spec: str) -> tuple[int, float] | None:
    """Parses "10/15m" into (10, 900). "0" and "off" turn the limit off (None)."""
    spec = spec.strip().lower()
    if spec in ("0", "off"):
        return None
    m = _PERIOD.match(spec)
    if not m or int(m[1]) < 1:
        raise SystemExit(f"{name} is count/period like 10/15m (s, m or h), or 0 to turn it off — got {spec!r}")
    return int(m[1]), int(m[2] or 1) * _UNIT[m[3]]


class Limiter:
    """A token bucket: the first `count` can be spent at once, then it refills `count` per period.

    It is only called from one event loop, so no lock is needed as long as there is no await
    between check and spend. Where there is one (the DB and argon2 in sign-in), a burst of
    requests would all pass check. Such callers spend first with take and refund on success.
    """

    def __init__(self, env: str, spec: str, message: str) -> None:
        self.rate = parse(env, spec)
        self.message = message
        self._buckets: dict[str, tuple[float, float]] = {}  # key → (tokens left, as of when)
        self._spent = 0

    def _level(self, key: str, now: float) -> float:
        count, period = self.rate
        tokens, at = self._buckets.get(key, (count, now))
        return min(count, tokens + (now - at) * count / period)

    def check(self, key: str) -> None:
        """Only looks whether a token is left, and raises 429 if not.

        Called first where only failures count, as in sign-in.
        """
        if self.rate is None:
            return
        now = time.monotonic()
        level = self._level(key, now)
        if level < 1:
            count, period = self.rate
            wait = max(1, math.ceil((1 - level) * period / count))
            raise ApiError(429, "rate_limited", f"{self.message} — try again in {wait} seconds",
                           headers={"Retry-After": str(wait)})

    def spend(self, key: str) -> None:
        if self.rate is None:
            return
        now = time.monotonic()
        self._buckets[key] = (max(0.0, self._level(key, now) - 1), now)
        self._spent += 1
        if self._spent % _SWEEP_EVERY == 0:
            count = self.rate[0]
            self._buckets = {k: v for k, v in self._buckets.items() if self._level(k, now) < count}

    def take(self, key: str) -> None:
        self.check(key)
        self.spend(key)

    def refund(self, key: str) -> None:
        """Gives back the one token take spent, on success where only failures count."""
        if self.rate is None:
            return
        now = time.monotonic()
        self._buckets[key] = (min(self.rate[0], self._level(key, now) + 1), now)

    def reset(self) -> None:
        self._buckets.clear()


def client_ip(request: Request) -> str:
    """Returns the client's address as seen through the proxies.

    uvicorn has already replaced it with the X-Forwarded-For of the proxies it trusts
    (config.TRUSTED_PROXIES).
    """
    return request.client.host if request.client else "-"


LOGIN = Limiter("SERGO_RATE_LOGIN", config.RATE_LOGIN, "Too many failed sign-ins for this account from here")
SIGNUP = Limiter("SERGO_RATE_SIGNUP", config.RATE_SIGNUP, "Too many sign-ups from here")
KEY_IP = Limiter("SERGO_RATE_KEY_IP", config.RATE_KEY_IP, "Too many requests with this key from here")
KEY = Limiter("SERGO_RATE_KEY", config.RATE_KEY, "Too many requests with this key")
SEARCH = Limiter("SERGO_RATE_SEARCH", config.RATE_SEARCH, "Too many searches")
UPLOAD = Limiter("SERGO_RATE_UPLOAD", config.RATE_UPLOAD, "Too many uploads")
PEOPLE = Limiter("SERGO_RATE_PEOPLE", config.RATE_PEOPLE, "Too many people searches")
MAIL = Limiter("SERGO_RATE_MAIL", config.RATE_MAIL, "Too many emails to this address")
OAUTH = Limiter("SERGO_RATE_OAUTH", config.RATE_OAUTH, "Too many sign-ins from here")
MAIL_IP = Limiter("SERGO_RATE_MAIL_IP", config.RATE_MAIL_IP, "Too many email requests from here")
