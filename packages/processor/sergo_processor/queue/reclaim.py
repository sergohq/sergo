"""Reclaiming: taking back running jobs whose holder is gone."""

import logging
from datetime import timedelta

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from sergo_processor import registry
from sergo_processor.queue._common import FORGET_KEY, J, fail_waiting
from sergo_processor.tables import processor_instances, processor_jobs

log = logging.getLogger(__name__)


async def reclaim_gone(db: AsyncEngine, delay: timedelta = timedelta(0)) -> tuple[int, int]:
    """Takes back `running` rows whose holder is gone. Returns (requeued, failed).

    It covers every instance's rows, not only the caller's, so when an image dies completely
    another image returns its jobs. A requeued job becomes claimable after `delay`, so whatever
    killed the process (OOM, for example) does not repeat at once. A cancelled row whose holder
    died only has the holder cleared.

    A holder is gone when its lease has expired or its instance has stopped its heartbeat
    (registry.STALE_SECONDS). Waiting for the lease alone would leave the documents of a dead
    processor showing as Processing for the full five minutes.
    """
    stale = select(processor_instances.c.id).where(
        processor_instances.c.last_seen_at
        < func.now() - text(f"interval '{registry.STALE_SECONDS} seconds'"))
    async with db.begin() as conn:
        out = await _reclaim(conn, (J.lease_until < func.now(),), "lease expired", delay)
        more = await _reclaim(conn, (J.claimed_by.in_(stale),), "the processor stopped", delay)
        await conn.execute(
            update(processor_jobs)
            .where(J.status == "cancelled", J.claimed_by.is_not(None),
                   (J.lease_until < func.now()) | J.claimed_by.in_(stale))
            .values(claimed_by=None, lease_until=None, updated_at=func.now())
        )
    requeued, failed = out[0] + more[0], out[1] + more[1]
    if requeued or failed:
        log.warning("reclaimed jobs of gone runners: %d requeued, %d failed", requeued, failed)
    return requeued, failed


async def reclaim_own(db: AsyncEngine, instance_id: str) -> tuple[int, int]:
    """Takes back the `running` rows a starting instance finds under its own id, without waiting
    for the lease. A restarted container keeps its hostname and pid, so the holder of those rows
    is the previous, dead run of the same instance."""
    async with db.begin() as conn:
        requeued, failed = await _reclaim(
            conn, (J.claimed_by == instance_id,), "the processor restarted", timedelta(0))
    if requeued or failed:
        log.warning("reclaimed my jobs from before the restart: %d requeued, %d failed",
                    requeued, failed)
    return requeued, failed


async def _reclaim(conn: AsyncConnection, gone_when: tuple, reason: str,
                   delay: timedelta) -> tuple[int, int]:
    """Moves `running` rows that match `gone_when` to `queued` while attempts remain, and to
    `failed` otherwise. `reason` goes into the error column."""
    running = (J.status == "running", *gone_when)
    gone = {"claimed_by": None, "lease_until": None, "updated_at": func.now()}
    requeued = await conn.execute(
        update(processor_jobs)
        .where(*running, J.attempts < J.max_attempts)
        .values(status="queued", error=reason, run_after=func.now() + delay, **gone)
    )
    failed = (
        await conn.execute(
            update(processor_jobs)
            .where(*running)
            .values(status="failed", error=reason, finished_at=func.now(), **gone, **FORGET_KEY)
            .returning(J.kind, J.document_id, J.rendition_format)
        )
    ).all()
    for row in failed:
        if row.kind == "render":
            await fail_waiting(conn, row.document_id, row.rendition_format, reason)
    return requeued.rowcount, len(failed)
