"""What the API's billing and estimates read from jobs and parts."""

from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_processor.queue._common import FINISHED, J, P
from sergo_processor.tables import processor_jobs


async def due_for_settling(conn: AsyncConnection, limit: int) -> list[Any]:
    """Jobs ready to be settled: billed, finished, not settled yet, and let go by their holder (no
    holder, or an expired lease). The API's billing loop reads them and calls mark_settled for
    each."""
    rows = await conn.execute(
        select(J.id, J.document_id, J.billed_to, J.status, J.reserved, J.input_tokens,
               J.output_tokens, J.input_price, J.output_price)
        .where(J.billed_to.is_not(None), J.settled_at.is_(None), J.status.in_(FINISHED),
               J.claimed_by.is_(None) | (J.lease_until < func.now()))
        .order_by(J.id)
        .limit(limit)
    )
    return list(rows.mappings())


async def mark_settled(conn: AsyncConnection, job_id: int) -> bool:
    """Marks the job settled, in the same transaction as the API's ledger entry. False means it
    was settled already."""
    result = await conn.execute(
        update(processor_jobs)
        .where(J.id == job_id, J.settled_at.is_(None))
        .values(settled_at=func.now())
    )
    return result.rowcount == 1


async def recent_part_tokens(
    conn: AsyncConnection, model_id: str, processor_id: str, window: int
) -> tuple[int, int, int]:
    """(mean input tokens, mean output tokens, sample size) over the most recent `window` parts
    run with this model and processor. Parts with zero tokens (tests, errors) are left out. The
    API bases its measured estimate on this."""
    recent = (
        select(P.input_tokens, P.output_tokens)
        .join(processor_jobs, J.id == P.job_id)
        .where(J.model_id == model_id, J.processor_id == processor_id, P.input_tokens > 0)
        .order_by(P.job_id.desc(), P.part.desc())
        .limit(window)
        .subquery()
    )
    row = (
        await conn.execute(
            select(
                func.coalesce(func.round(func.avg(recent.c.input_tokens)), 0),
                func.coalesce(func.round(func.avg(recent.c.output_tokens)), 0),
                func.count(),
            )
        )
    ).one()
    return int(row[0]), int(row[1]), int(row[2])


async def prune_parts(conn: AsyncConnection, keep: int = 2) -> int:
    """Deletes parts except those of each document's last `keep` successful process jobs. Returns
    the number of rows deleted. The API's housekeeping calls it.

    Parts of unfinished jobs are kept because a retry resumes from them, and parts of unsettled
    jobs because they may be needed to check the usage. Settling reads the token totals on the job
    row, so deleting parts leaves the ledger intact.
    """
    result = await conn.execute(
        text(
            "DELETE FROM processor_job_parts p USING processor_jobs j "
            "WHERE p.job_id = j.id AND j.status NOT IN ('waiting', 'queued', 'running') "
            "  AND (j.billed_to IS NULL OR j.settled_at IS NOT NULL) "
            "  AND j.id NOT IN ("
            "    SELECT id FROM ("
            "      SELECT id, row_number() OVER (PARTITION BY document_id ORDER BY id DESC) AS n "
            "      FROM processor_jobs WHERE kind = 'process' AND status = 'done') k "
            "    WHERE n <= :keep)"
        ),
        {"keep": keep},
    )
    return result.rowcount
