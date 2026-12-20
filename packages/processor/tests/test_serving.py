"""The serving loop: filling a pool's slots, and the command line of an image. Uses a fake claim,
with no database."""

import asyncio
from types import SimpleNamespace

import pytest

from sergo_processor import serving
from sergo_processor.serving import Pool, Slots


class Fake:
    version = "1"

    def __init__(self, pid: str) -> None:
        self.id = pid


def _claim(queue: list[str], asked: list[list[str]] | None = None):
    """A stand-in for a queue of processor ids in arrival order: claims the first job among the
    given ids."""
    seq = iter(range(1000))

    async def claim(pids):
        if asked is not None:
            asked.append(list(pids))
        for i, pid in enumerate(queue):
            if pid in pids:
                del queue[i]
                return SimpleNamespace(job=SimpleNamespace(id=next(seq), processor_id=pid))
        return None

    return claim


async def test_free_slots_take_the_oldest_jobs_of_the_pool():
    gate = asyncio.Event()
    started: list[str] = []
    asked: list[list[str]] = []

    async def run(handle, processor):
        started.append(processor.id)
        await gate.wait()

    slots = Slots(Pool("cpu", (Fake("a"), Fake("b"), Fake("c")), slots=4))
    # jobs of another pool (x) are left alone
    await slots.fill(_claim(["a", "a", "x", "a", "b", "c"], asked), run)
    await asyncio.sleep(0)
    # arrival order across processors: one claim per slot, covering all processors of the pool
    assert started == ["a", "a", "a", "b"]
    assert asked == [["a", "b", "c"]] * 4
    assert len(slots.running) == 4
    # no claim when the pool is full
    await slots.fill(_claim(["c"]), run)
    assert len(slots.running) == 4
    gate.set()
    await asyncio.gather(*slots.running)
    assert not slots.running


POOLS = [Pool("cpu", (Fake("a"), Fake("b")), slots=2), Pool("io", (Fake("c"),), slots=16)]
CONNECTIONS = {"cpu": 2, "io": 3}


def test_all_pools_are_served_when_none_is_named():
    chosen = serving.select(POOLS, None)
    assert [p.name for p in chosen] == ["cpu", "io"]
    assert serving.db_pool(chosen, CONNECTIONS) == 6  # one more than the pools need, for polling


def test_named_pools_are_served_alone_with_their_own_connections():
    assert [p.name for p in serving.select(POOLS, ["io"])] == ["io"]
    assert serving.db_pool(serving.select(POOLS, ["cpu"]), CONNECTIONS) == 3
    assert serving.db_pool(serving.select(POOLS, ["io"]), CONNECTIONS) == 4


def test_pool_option_is_repeatable_and_optional():
    parser = serving.parser("image", POOLS)
    assert parser.parse_args(["serve", "--pool", "cpu", "--pool", "io"]).pool == ["cpu", "io"]
    assert parser.parse_args(["serve"]).pool is None
    assert parser.parse_args(["announce"]).command == "announce"


def test_unknown_pool_is_rejected(capsys):
    with pytest.raises(SystemExit):
        serving.parser("image", POOLS).parse_args(["serve", "--pool", "gpu"])
    assert "invalid choice: 'gpu'" in capsys.readouterr().err
