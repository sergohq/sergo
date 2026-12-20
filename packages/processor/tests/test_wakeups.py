"""Wakeups: the trigger's notifications, the Wakeups event and reconnect, and the timeout up to
`run_after`."""

import asyncio
from datetime import timedelta

import psycopg
from sqlalchemy import text

from sergo_processor import queue
from sergo_processor.contract import Host
from sergo_processor.storage import FsStore
from sergo_processor.wakeups import Wakeups


async def _submit(db, doc_id, processor_id="a.test"):
    async with db.begin() as conn:
        await conn.execute(
            text("INSERT INTO documents (id, name) VALUES (:id, 'a.txt')"), {"id": doc_id}
        )
        await queue.submit(conn, doc_id, queue.Work(processor_id, None, None))


async def _until(event, timeout=5.0):
    await asyncio.wait_for(event.wait(), timeout)


async def test_trigger_notifies_when_a_job_can_be_claimed(db, tmp_path):
    dsn = db.url.set(drivername="postgresql").render_as_string(hide_password=False)
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as listen:
        await listen.execute("LISTEN processor_jobs")
        got: list[str] = []

        async def drain():
            # drain the pending notifications; stop after a short wait when none arrive
            async for note in listen.notifies(timeout=0.5):
                got.append(note.payload)

        await _submit(db, "d1")  # inserted as queued
        await drain()
        assert got == ["a.test"]

        got.clear()
        host = Host(db, FsStore(tmp_path), image="test")
        handle = await host.claim(["a.test"])
        await drain()
        assert got == []  # turning running sends nothing
        await handle.reject("broken")  # leaves running: the model limit may have freed up
        await drain()
        assert got == ["a.test"]


async def test_wakeups_set_the_event_for_own_processors_only(db, tmp_path):
    host = Host(db, FsStore(tmp_path), image="test")
    wake = Wakeups(host, ["a.test"])
    wake.start()
    try:
        await _until(wake.event)  # once right after connecting, for anything missed before
        wake.event.clear()
        await _submit(db, "other", "b.test")
        await asyncio.sleep(0.5)
        assert not wake.event.is_set()
        await _submit(db, "mine", "a.test")
        await _until(wake.event)
    finally:
        await wake.close()


async def test_wakeups_reconnect_after_the_connection_drops(db, tmp_path):
    host = Host(db, FsStore(tmp_path), image="test")
    wake = Wakeups(host, ["a.test"])
    wake.start()
    try:
        await _until(wake.event)
        wake.event.clear()
        async with db.begin() as conn:
            await conn.execute(text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE query = 'LISTEN processor_jobs' AND pid <> pg_backend_pid()"))
        # wake after a reconnect, since something may have been missed
        await _until(wake.event, timeout=10)
        wake.event.clear()
        await _submit(db, "after", "a.test")
        await _until(wake.event)
    finally:
        await wake.close()


async def test_timeout_wakes_at_the_earliest_run_after(db, tmp_path):
    host = Host(db, FsStore(tmp_path), image="test")
    wake = Wakeups(host, ["a.test"])
    poll = timedelta(seconds=60)
    assert await wake.timeout(poll) == poll
    await _submit(db, "d1")
    # a retry: claimable again in 30 seconds
    handle = await host.claim(["a.test"])
    await handle.retry("upstream down")
    left = await wake.timeout(poll)
    assert timedelta(seconds=25) < left <= timedelta(seconds=30)
    # another processor's wait does not matter
    assert await Wakeups(host, ["b.test"]).timeout(poll) == poll


async def test_sleep_wakes_on_a_notice_and_clears_it(db, tmp_path):
    host = Host(db, FsStore(tmp_path), image="test")
    stopping = asyncio.Event()
    async with Wakeups(host, ["a.test"]) as wake:
        await _until(wake.event)
        # a notification that already arrived wakes at once and clears the flag; the next sleep waits
        # for a new one
        await asyncio.wait_for(wake.sleep(timedelta(seconds=60), stopping), 1)
        assert not wake.event.is_set()
        sleeping = asyncio.create_task(wake.sleep(timedelta(seconds=60), stopping))
        await asyncio.sleep(0.3)
        assert not sleeping.done()
        await _submit(db, "d1")
        await asyncio.wait_for(sleeping, 5)
