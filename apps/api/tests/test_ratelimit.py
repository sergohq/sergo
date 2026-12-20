import pytest

from sergo.core import ratelimit
from sergo.core.errors import ApiError


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(ratelimit, "time", c)
    return c


@pytest.mark.parametrize("spec, rate", [
    ("10/15m", (10, 900)), ("5/s", (5, 1)), ("3/2h", (3, 7200)), (" 20/1H ", (20, 3600)),
])
def test_parse(spec, rate):
    assert ratelimit.parse("X", spec) == rate


@pytest.mark.parametrize("spec", ["0", "off", "OFF"])
def test_parse_off(spec):
    assert ratelimit.parse("X", spec) is None


@pytest.mark.parametrize("spec", ["", "10", "10/m/", "0/1m", "ten/1m", "10/1d"])
def test_parse_refuses(spec):
    with pytest.raises(SystemExit, match="X is count/period"):
        ratelimit.parse("X", spec)


def test_bucket_runs_out_then_refills(clock):
    lim = ratelimit.Limiter("X", "3/1m", "Too many")
    for _ in range(3):
        lim.take("k")
    with pytest.raises(ApiError) as exc:
        lim.take("k")
    assert exc.value.status == 429
    # One token comes back every 20 seconds
    assert exc.value.headers == {"Retry-After": "20"}
    clock.now += 20
    lim.take("k")
    with pytest.raises(ApiError):
        lim.take("k")


def test_keys_are_counted_apart(clock):
    lim = ratelimit.Limiter("X", "1/1h", "Too many")
    lim.take("a")
    lim.take("b")
    with pytest.raises(ApiError):
        lim.take("a")


def test_refund_gives_back_one(clock):
    lim = ratelimit.Limiter("X", "2/1h", "Too many")
    lim.take("k")
    lim.take("k")
    lim.refund("k")
    lim.take("k")
    with pytest.raises(ApiError):
        lim.take("k")


def test_refund_never_goes_over_the_count(clock):
    lim = ratelimit.Limiter("X", "1/1h", "Too many")
    lim.refund("k")
    lim.refund("k")
    lim.take("k")
    with pytest.raises(ApiError):
        lim.take("k")


def test_off_never_limits(clock):
    lim = ratelimit.Limiter("X", "off", "Too many")
    for _ in range(100):
        lim.take("k")
    lim.refund("k")
