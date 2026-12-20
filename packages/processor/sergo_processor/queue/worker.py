"""What a processor does with jobs: claim one, keep it alive, record parts and end it.

Every write to a claimed job is guarded (see `guard`). A function returns False when its write
matched no row, which means the job was cancelled or reclaimed and the holder must stop.
"""

from collections.abc import Sequence
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from sergo_processor.processor import Model, PartResult
from sergo_processor.queue._common import (
    DEFAULT_LEASE,
    FORGET_KEY,
    J,
    Job,
    P,
    R,
    fail_waiting,
    guard,
)
from sergo_processor.tables import processor_job_parts, processor_jobs, processor_renditions


def _job(row: Any) -> Job:
    model = None
    if row.model_id:
        model = Model(row.model_id, row.model_provider_id, row.model_api, row.model_endpoint,
                      row.provider_model, row.model_api_key)
    return Job(
        id=row.id,
        document_id=row.document_id,
        kind=row.kind,
        processor_id=row.processor_id,
        rendition_format=row.rendition_format,
        options=row.options,
        attempts=row.attempts,
        max_attempts=row.max_attempts,
        claimed_by=row.claimed_by,
        model=model,
        model_retry_seconds=row.model_retry_seconds,
    )


async def claim(
    db: AsyncEngine, processor_ids: Sequence[str], claimed_by: str, lease: timedelta = DEFAULT_LEASE
) -> Job | None:
    """Moves one queued job of these processors to `running`. Across all of them, render jobs come
    first (a user is usually waiting for the rendition), then lower `priority`, then older jobs.

    Skips jobs whose `run_after` has not passed and jobs whose model already has
    `model_max_concurrency` jobs running. Claiming one job at a time lets that count include the
    jobs claimed a moment ago. Two instances claiming at the same instant can exceed the limit
    briefly. The provider's 429 and defer() absorb the excess.
    """
    other = processor_jobs.alias("other")
    busy = (
        select(func.count())
        .select_from(other)
        .where(other.c.model_id == J.model_id, other.c.status == "running")
        .scalar_subquery()
    )
    picked = (
        select(J.id)
        .where(
            J.processor_id.in_(processor_ids),
            J.status == "queued",
            (J.run_after.is_(None)) | (J.run_after <= func.now()),
            (J.model_id.is_(None)) | (busy < func.coalesce(J.model_max_concurrency, 1)),
        )
        .order_by(J.kind == "process", J.priority, J.id)
        .limit(1)
        .with_for_update(skip_locked=True)
        .cte("picked")
    )
    async with db.begin() as conn:
        row = (
            await conn.execute(
                update(processor_jobs)
                .where(J.id == picked.columns.id)
                .values(
                    status="running",
                    claimed_by=claimed_by,
                    lease_until=func.now() + lease,
                    run_after=None,
                    attempts=J.attempts + 1,
                    started_at=func.now(),
                    updated_at=func.now(),
                )
                .returning(processor_jobs)
            )
        ).first()
    return _job(row) if row else None


async def next_due(db: AsyncEngine, processor_ids: list[str]) -> float | None:
    """Seconds until the earliest future `run_after` among these processors' queued jobs, or None.

    Retries and 429 waits become claimable as time passes, with no notification. The loop uses
    this to wake up at that moment.
    """
    async with db.connect() as conn:
        due = (
            await conn.execute(
                select(func.extract("epoch", func.min(J.run_after) - func.now())).where(
                    J.processor_id.in_(processor_ids), J.status == "queued",
                    J.run_after > func.now(),
                )
            )
        ).scalar()
    return None if due is None else max(float(due), 0.0)


async def extend(db: AsyncEngine, job: Job, lease: timedelta = DEFAULT_LEASE) -> bool:
    """Extends the lease. False means the job was cancelled or reclaimed: the holder stops."""
    async with db.begin() as conn:
        result = await conn.execute(
            update(processor_jobs)
            .where(*guard(job))
            .values(lease_until=func.now() + lease, updated_at=func.now())
        )
    return result.rowcount == 1


async def record_part(
    db: AsyncEngine, job: Job, part: int, result: PartResult, lease: timedelta = DEFAULT_LEASE
) -> bool:
    """Stores one finished part, adds its usage to the job and extends the lease. False means the
    job was cancelled meanwhile.

    The part and the usage are written whatever the status: a part that ran after a cancellation
    still cost money and must be billed. Only the lease extension is guarded, which is how the
    holder learns whether the job is still its own.
    """
    values = {
        "text": result.text, "input_tokens": result.input_tokens,
        "output_tokens": result.output_tokens, "warnings": result.warnings,
        "page": result.page,
    }
    stmt = insert(processor_job_parts).values(job_id=job.id, part=part, **values)
    async with db.begin() as conn:
        await conn.execute(
            stmt.on_conflict_do_update(index_elements=[P.job_id, P.part], set_=values)
        )
        await conn.execute(
            update(processor_jobs)
            .where(J.id == job.id)
            .values(
                input_tokens=J.input_tokens + result.input_tokens,
                output_tokens=J.output_tokens + result.output_tokens,
            )
        )
        mine = await conn.execute(
            update(processor_jobs)
            .where(*guard(job))
            .values(lease_until=func.now() + lease, updated_at=func.now())
        )
    return mine.rowcount == 1


async def job_parts(conn: AsyncConnection, job_id: int) -> dict[int, PartResult]:
    """The job's finished parts, which a retry skips."""
    rows = await conn.execute(select(processor_job_parts).where(P.job_id == job_id))
    return {
        r.part: PartResult(
            r.text, r.input_tokens, r.output_tokens, list(r.warnings or []), page=r.page
        )
        for r in rows
    }


def _done(warnings: list[str], version: str | None) -> dict[str, Any]:
    return {
        "processor_version": version,
        "status": "done",
        "warnings": warnings,
        "claimed_by": None,
        "lease_until": None,
        "finished_at": func.now(),
        "updated_at": func.now(),
        **FORGET_KEY,
    }


async def finish(
    conn: AsyncConnection, job: Job, warnings: list[str], version: str | None = None
) -> bool:
    """Ends a process job as `done`. False means it was cancelled meanwhile: the caller rolls
    back."""
    result = await conn.execute(
        update(processor_jobs).where(*guard(job)).values(**_done(warnings, version))
    )
    return result.rowcount == 1


async def finish_render(
    conn: AsyncConnection,
    job: Job,
    warnings: list[str],
    *,
    path: str,
    page_count: int | None = None,
    version: str | None = None,
) -> bool:
    """Ends a render job as `done`, upserts the rendition row and queues the process jobs waiting
    for that rendition. False means it was cancelled meanwhile: the caller rolls back."""
    result = await conn.execute(
        update(processor_jobs).where(*guard(job)).values(**_done(warnings, version))
    )
    if result.rowcount != 1:
        return False
    values = {"path": path, "page_count": page_count, "processor_id": job.processor_id,
              "processor_version": version}
    stmt = insert(processor_renditions).values(
        document_id=job.document_id, format=job.rendition_format, **values
    )
    await conn.execute(
        stmt.on_conflict_do_update(
            index_elements=[R.document_id, R.format],
            set_={**values, "created_at": func.now()},
        )
    )
    await conn.execute(
        update(processor_jobs)
        .where(
            J.document_id == job.document_id,
            J.kind == "process",
            J.status == "waiting",
            J.rendition_format == job.rendition_format,
        )
        .values(status="queued", updated_at=func.now())
    )
    return True


async def fail(
    db: AsyncEngine, job: Job, error: str, *, retry: bool, delay: timedelta = timedelta(0),
    version: str | None = None,
) -> bool:
    """Ends an attempt that raised. With `retry` and attempts left, the job is queued again after
    `delay`. Otherwise it is `failed`, and so are the process jobs waiting for its rendition if
    it is a render job."""
    final = not (retry and job.attempts < job.max_attempts)
    if final:
        values: dict[str, Any] = {"status": "failed", "finished_at": func.now(), **FORGET_KEY}
    else:
        values = {"status": "queued", "run_after": func.now() + delay}
    async with db.begin() as conn:
        result = await conn.execute(
            update(processor_jobs)
            .where(*guard(job))
            .values(error=error, claimed_by=None, lease_until=None, updated_at=func.now(),
                    processor_version=version or J.processor_version, **values)
        )
        if result.rowcount == 1 and final and job.kind == "render":
            await fail_waiting(conn, job.document_id, job.rendition_format, error)
    return result.rowcount == 1


async def defer(db: AsyncEngine, job: Job, after: timedelta, reason: str) -> bool:
    """Told to wait (429). This is not a failure, so the attempt is given back and the job becomes
    claimable again after `after`. Finished parts stay, so the job resumes where it stopped, and a
    long rate limit never ends it as failed."""
    async with db.begin() as conn:
        result = await conn.execute(
            update(processor_jobs)
            .where(*guard(job))
            .values(
                status="queued", attempts=J.attempts - 1, run_after=func.now() + after,
                error=reason, claimed_by=None, lease_until=None, updated_at=func.now(),
            )
        )
    return result.rowcount == 1


async def release(db: AsyncEngine, job: Job) -> None:
    """Called by a holder that stopped after learning of a cancellation. Clears the holder only
    while the row still carries its name.

    A holder left on a cancelled row means "this may still be running". Settling waits until the
    holder is cleared or the lease has expired.
    """
    async with db.begin() as conn:
        await conn.execute(
            update(processor_jobs)
            .where(J.id == job.id, J.claimed_by == job.claimed_by, J.status != "running")
            .values(claimed_by=None, lease_until=None, updated_at=func.now())
        )


async def cancel_claimed(db: AsyncEngine, job: Job) -> None:
    """Cancels a claimed job whose document is gone or in the trash, and clears the holder.

    The API cancels jobs when it trashes a document, so this is a safety net. A row that is
    already cancelled but still carries this holder's name is cleared as well.
    """
    async with db.begin() as conn:
        await conn.execute(
            update(processor_jobs)
            .where(J.id == job.id, J.claimed_by == job.claimed_by)
            .values(status="cancelled", finished_at=func.now(), claimed_by=None, lease_until=None,
                    updated_at=func.now(), **FORGET_KEY)
        )
