"""Document-level operations the API runs on jobs: cancel, remove from search, purge, and
removing a processor."""

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_processor import registry
from sergo_processor.queue._common import FORGET_KEY, UNFINISHED, J, P, R, fail_waiting
from sergo_processor.tables import processor_job_parts, processor_jobs, processor_renditions


async def _cancel(conn: AsyncConnection, document_id: str, *, kinds: tuple[str, ...]) -> int:
    result = await conn.execute(
        update(processor_jobs)
        .where(J.document_id == document_id, J.kind.in_(kinds), J.status.in_(UNFINISHED))
        .values(status="cancelled", finished_at=func.now(), updated_at=func.now(), **FORGET_KEY)
    )
    return result.rowcount


async def cancel_document(conn: AsyncConnection, document_id: str) -> int:
    """Cancels every waiting, queued or running job of the document. Used by Cancel processing
    and by moving a document to the trash.

    `done` and `failed` rows stay, so the processing history is kept. If an earlier run finished,
    the document falls back to that result and its chunks. Otherwise it is Not processed. The
    holder learns of the cancellation when its next write matches no row.
    """
    return await _cancel(conn, document_id, kinds=("render", "process"))


async def remove_results(conn: AsyncConnection, document_id: str) -> int:
    """The job side of Remove from search: cancels running jobs and marks finished process jobs
    `removed`.

    Document status ignores `cancelled` and `removed` jobs, so the document becomes Not processed
    while the rows stay as history. The API deletes the chunks in the same transaction.
    Renditions depend only on the original and are kept.
    """
    n = await cancel_document(conn, document_id)
    result = await conn.execute(
        update(processor_jobs)
        .where(
            J.document_id == document_id, J.kind == "process", J.status.in_(("done", "failed"))
        )
        .values(status="removed", updated_at=func.now())
    )
    return n + result.rowcount


async def purge_document(conn: AsyncConnection, document_id: str) -> int:
    """Deletes every job and rendition row of the document, whatever the status. Returns the
    number of jobs deleted. For permanent deletion only.

    The processing history goes with the document. Everything else uses cancel_document, which
    keeps finished jobs. The API's housekeeping deletes the rendition files under `derived/{doc}`.
    """
    await conn.execute(delete(processor_renditions).where(R.document_id == document_id))
    ids = select(J.id).where(J.document_id == document_id).scalar_subquery()
    await conn.execute(delete(processor_job_parts).where(P.job_id.in_(ids)))
    result = await conn.execute(delete(processor_jobs).where(J.document_id == document_id))
    return result.rowcount


async def remove_processor(conn: AsyncConnection, processor_id: str) -> None:
    """Deletes the row of a processor that was taken out of service and fails the jobs waiting for
    it. Left alone, those jobs would stay queued forever.

    If it was a converter, the process jobs waiting for its renditions fail too: the render job
    they wait for is gone.
    """
    reason = "Processor removed"
    failed = (
        await conn.execute(
            update(processor_jobs)
            .where(J.processor_id == processor_id, J.status.in_(("waiting", "queued")))
            .values(status="failed", error=reason, finished_at=func.now(), updated_at=func.now(),
                    **FORGET_KEY)
            .returning(J.kind, J.document_id, J.rendition_format)
        )
    ).all()
    for row in failed:
        if row.kind == "render":
            await fail_waiting(conn, row.document_id, row.rendition_format, reason)
    await registry.forget(conn, processor_id)
