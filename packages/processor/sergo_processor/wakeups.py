"""Wakes the loop as soon as a job becomes claimable, instead of at the next poll. A helper: without
it an image only polls.

    async with Wakeups(host, ids) as wake   opens a connection used only for LISTEN and closes it
                                            on exit. It reconnects when the connection drops and
                                            wakes the loop once after connecting, for whatever
                                            was missed
    wake.sleep(poll, stopping, tasks)        sleeps until there is something to do: a
                                            notification, one of the instance's jobs ending, the
                                            earliest `run_after` (retry or 429 wait), the poll
                                            interval or shutdown, whichever comes first

The trigger in tables.NOTIFY_DDL sends the notifications. NOTIFY is fire-and-forget, so anything
sent while the connection is down is lost. Polling is therefore what guarantees progress and this
is a hint (docs/internals.md, "Wakeups"). It uses one connection outside the pool. LISTEN does not
work through pgbouncer in transaction mode, so pass a DSN that reaches Postgres directly there.
"""

import asyncio
import logging
from collections.abc import Iterable
from datetime import timedelta
from typing import Self

import psycopg
from sqlalchemy.exc import SQLAlchemyError

from sergo_processor import queue
from sergo_processor.contract import Host
from sergo_processor.tables import NOTIFY_CHANNEL

log = logging.getLogger(__name__)

# Ceiling of the wait before reconnecting, which starts at 1 second and doubles.
RECONNECT_MAX = 30.0


class Wakeups:
    def __init__(self, host: Host, processor_ids: Iterable[str], dsn: str | None = None) -> None:
        self.host = host
        self.processor_ids = list(processor_ids)
        # psycopg takes a libpq URL, without SQLAlchemy's "+psycopg" driver suffix.
        self.dsn = dsn or host.db.url.set(drivername="postgresql").render_as_string(
            hide_password=False
        )
        self.event = asyncio.Event()
        self._task: asyncio.Task | None = None

    async def __aenter__(self) -> Self:
        self.start()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    def start(self) -> None:
        self._task = asyncio.create_task(self._listen(), name="wakeups")

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def sleep(
        self, poll: timedelta, stopping: asyncio.Event, tasks: Iterable[asyncio.Task] = ()
    ) -> None:
        """Sleeps until there is something to do. The notification flag is cleared right after
        waking, so one that arrives while the loop is claiming wakes the next sleep at once."""
        try:
            timeout = await self.timeout(poll)
        except SQLAlchemyError as exc:
            # Usually a brief DB outage. Sleep for the poll interval. The listener wakes the loop
            # when it reconnects.
            log.warning("could not read the next run_after: %s", exc)
            timeout = poll
        await _nap(timeout, stopping, tasks, self.event)
        self.event.clear()

    async def timeout(self, poll: timedelta) -> timedelta:
        due = await queue.next_due(self.host.db, self.processor_ids)
        if due is None:
            return poll
        return min(poll, timedelta(seconds=due))

    async def _listen(self) -> None:
        wanted = set(self.processor_ids)
        delay = 1.0
        while True:
            try:
                # Keepalives reveal a connection that died silently. Polling covers the rest.
                async with await psycopg.AsyncConnection.connect(
                    self.dsn, autocommit=True, keepalives=1, keepalives_idle=30,
                    keepalives_interval=10, keepalives_count=3,
                ) as conn:
                    await conn.execute(f"LISTEN {NOTIFY_CHANNEL}")
                    log.info("listening for %s", NOTIFY_CHANNEL)
                    delay = 1.0
                    self.event.set()  # for notifications missed while not connected
                    async for note in conn.notifies():
                        if note.payload in wanted:
                            self.event.set()
            except (psycopg.Error, OSError) as exc:
                log.warning("listen connection lost, retrying in %.0fs: %s", delay, exc)
            await asyncio.sleep(delay)
            delay = min(delay * 2, RECONNECT_MAX)


async def _nap(
    timeout: timedelta, stopping: asyncio.Event, tasks: Iterable[asyncio.Task], wake: asyncio.Event
) -> None:
    """Sleeps for `timeout`, or until shutdown, a wakeup or one of the tasks ending."""
    events = [asyncio.ensure_future(e.wait()) for e in (stopping, wake)]
    try:
        await asyncio.wait(
            {*events, *tasks}, timeout=timeout.total_seconds(), return_when=asyncio.FIRST_COMPLETED
        )
    finally:
        for fut in events:
            fut.cancel()
