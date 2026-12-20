"""The loop of an image: claims jobs into each pool's free slots and runs them with job.run. A
helper, so an image may write its own loop instead.

    serve     starts up, fills the free slots of every pool on each wakeup, and on SIGTERM stops
              claiming, waits for the running jobs and leaves
    announce  only announces to the registry, to check how the options schema comes out
    main      the command line over the two: `serve [--pool NAME]` and `announce`

An image's main.py only defines its pools and its cap on DB connections, then calls this. A pool is
a set of processors that share slots. A free slot takes the next job of any processor in the pool,
in claim order. Wakeups decides when to wake: a notification, the next `run_after`, or the polling
interval, SERGO_PROCESSOR_POLL (seconds, default 60).
"""

import argparse
import asyncio
import dataclasses
import json
import logging
import os
import signal
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta

from sergo_processor import job
from sergo_processor.contract import Host, JobHandle
from sergo_processor.logs import configure_logging
from sergo_processor.processor import Processor
from sergo_processor.registry import Announcement
from sergo_processor.wakeups import Wakeups

log = logging.getLogger(__name__)

# Often enough to pick up what a lost notification missed. Retries and 429 waits wake the loop at
# their own time.
POLL = timedelta(seconds=60)

Claim = Callable[[Sequence[str]], Awaitable[JobHandle | None]]
Run = Callable[[JobHandle, Processor], Awaitable[None]]


@dataclass(frozen=True)
class Pool:
    """Processors that share slots, and how many of their jobs run at once."""

    name: str
    processors: tuple[Processor, ...]
    slots: int


class Slots:
    """The jobs running in one pool."""

    def __init__(self, pool: Pool) -> None:
        self.pool = pool
        self.running: set[asyncio.Task] = set()

    @property
    def free(self) -> int:
        return self.pool.slots - len(self.running)

    async def fill(self, claim: Claim, run: Run = job.run) -> None:
        """Claims jobs into the free slots and starts a task for each. Every claim covers all the
        processors of the pool."""
        by_id = {p.id: p for p in self.pool.processors}
        while self.free > 0 and (handle := await claim(list(by_id))):
            processor = by_id[handle.job.processor_id]
            task = asyncio.create_task(run(handle, processor), name=f"job-{handle.job.id}")
            self.running.add(task)
            task.add_done_callback(self.running.discard)


def processors(pools: list[Pool]) -> list[Processor]:
    return [p for pool in pools for p in pool.processors]


async def serve(image: str, pools: list[Pool], db_pool: int) -> None:
    """Serves the pools until SIGTERM or SIGINT, then waits for the running jobs and leaves.

    If the container's stop grace period ends first and the process is killed, the rows of those
    jobs stay `running` until they are reclaimed, and each loses an attempt. That is the price of
    having no way to give jobs back on shutdown.
    """
    all_slots = [Slots(pool) for pool in pools]
    poll = timedelta(seconds=float(os.environ.get("SERGO_PROCESSOR_POLL") or POLL.total_seconds()))
    stopping = _stop_event()

    def running() -> list[asyncio.Task]:
        return [t for slots in all_slots for t in slots.running]

    async with Host.from_env(image, db_pool) as host:
        await host.join([p.announcement() for p in processors(pools)],
                        slots=sum(pool.slots for pool in pools))
        async with Wakeups(host, [p.id for p in processors(pools)]) as wake:
            log.info("serving %s", "; ".join(
                f"{pool.name} ({pool.slots} slots): " + ", ".join(p.id for p in pool.processors)
                for pool in pools))
            while not stopping.is_set():
                try:
                    for slots in all_slots:
                        await slots.fill(host.claim)
                except Exception:
                    # Usually a brief DB outage. Try again on the next wakeup.
                    log.exception("claim failed")
                await wake.sleep(poll, stopping, running())
            log.info("stopping: waiting for %d running jobs", len(running()))
            await asyncio.gather(*running(), return_exceptions=True)
            await host.leave()


async def announce(image: str, pools: list[Pool], db_pool: int) -> list[Announcement]:
    async with Host.from_env(image, db_pool) as host:
        items = [p.announcement() for p in processors(pools)]
        await host.announce(items)
        return items


def select(pools: list[Pool], names: Sequence[str] | None) -> list[Pool]:
    """Returns the pools with the given names, or all pools if none are given."""
    return [pool for pool in pools if not names or pool.name in names]


def db_pool(pools: list[Pool], connections: dict[str, int]) -> int:
    """Returns the cap on DB connections for a process that serves these pools: what each pool
    needs (`connections`, by pool name), plus one for polling."""
    return 1 + sum(connections[pool.name] for pool in pools)


def parser(image: str, pools: list[Pool], prog: str | None = None) -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog=prog, description=f"processors: {image}")
    commands = root.add_subparsers(dest="command", required=True)
    serve_command = commands.add_parser("serve", help="Claim and run jobs until SIGTERM")
    serve_command.add_argument("--pool", action="append", choices=[pool.name for pool in pools],
                               help="Pool to serve (repeatable); all if omitted")
    commands.add_parser("announce", help="Write the processors to the registry and exit")
    return root


def main(image: str, pools: list[Pool], connections: dict[str, int], *,
         prog: str | None = None, argv: Sequence[str] | None = None) -> None:
    """The command line of an image, for its main.py to call.

        serve     The container's CMD. With --pool it serves the named pools only, so one image
                  can run as a service per pool. Without it, all of them
        announce  Writes the processors to the registry once, prints each announcement as a JSON
                  line and exits. Useful for checking the options schemas

    `connections` is the number of DB connections each pool needs, by pool name (see db_pool).
    """
    args = parser(image, pools, prog).parse_args(argv)
    configure_logging()
    if args.command == "serve":
        chosen = select(pools, args.pool)
        asyncio.run(serve(image, chosen, db_pool(chosen, connections)))
    else:
        for item in asyncio.run(announce(image, pools, db_pool(pools, connections))):
            print(json.dumps(dataclasses.asdict(item)))


def _stop_event() -> asyncio.Event:
    """An Event set by SIGTERM or SIGINT. Call it from a running loop."""
    event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, event.set)
    return event
