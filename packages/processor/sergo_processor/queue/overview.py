"""The queue as the admin screen shows it."""

from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_processor.queue._common import J


async def overview(conn: AsyncConnection, failures: int = 20) -> dict[str, Any]:
    """The queue as the admin screen shows it: job counts by processor and status, running jobs
    (oldest first) and recent failures. `document_name` comes from `documents` and is None for a
    document that was deleted."""
    counts: dict[str, dict[str, int]] = {}
    # Core's group_by does not take column positions (1, 2), so pass the expression itself.
    pid = func.coalesce(J.processor_id, "-")
    for r in await conn.execute(
        select(pid, J.status, func.count()).group_by(pid, J.status).order_by(pid, J.status)
    ):
        counts.setdefault(r[0], {})[r[1]] = r[2]
    running = await conn.execute(text(
        "SELECT j.id, j.processor_id, j.document_id, d.name AS document_name, j.attempts, "
        "       j.claimed_by, j.started_at, j.lease_until < now() AS lease_expired "
        "FROM processor_jobs j LEFT JOIN documents d ON d.id = j.document_id "
        "WHERE j.status = 'running' ORDER BY j.started_at"))
    # A failure is left out once a later job exists for the same work (document, kind, format):
    # reprocessing or reconverting has already superseded it.
    failed = await conn.execute(text(
        "SELECT j.id, j.processor_id, j.document_id, j.kind, j.rendition_format, "
        "       d.name AS document_name, j.finished_at AS at, "
        "       coalesce(j.error, '') AS error "
        "FROM processor_jobs j LEFT JOIN documents d ON d.id = j.document_id "
        "WHERE j.status = 'failed' AND NOT EXISTS ("
        "  SELECT 1 FROM processor_jobs l WHERE l.document_id = j.document_id AND l.kind = j.kind "
        "  AND l.rendition_format IS NOT DISTINCT FROM j.rendition_format AND l.id > j.id) "
        "ORDER BY j.id DESC LIMIT :n"), {"n": failures})
    return {"counts": counts, "running": list(running.mappings()),
            "failures": list(failed.mappings())}
