"""Renditions: requesting one, and reading what exists."""

from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_processor import registry
from sergo_processor.queue._common import J, R
from sergo_processor.registry import NoProcessor
from sergo_processor.tables import processor_jobs, processor_renditions, processors


async def request_rendition(
    conn: AsyncConnection, document_id: str, ext: str, fmt: str, *, speculative: bool = False,
    renew: bool = False,
) -> tuple[str, str | None]:
    """Makes sure the document gets a rendition in `fmt`. Returns ('ready' | 'pending' | 'failed',
    reason for the failure).

    'ready' means it exists. 'pending' means a render job is queued or running, possibly the one
    inserted just now. A partial unique index allows one unfinished render job per (document,
    format), so repeated calls run a single job. A conversion that failed before is tried again.

    `speculative` marks a request nobody is waiting for yet (an estimate made ahead of approval).
    Its job gets priority 1 and runs after the render jobs someone waits for. A later
    non-speculative request raises an already queued job to priority 0.

    `renew` remakes an existing rendition. When the job ends the row and file are replaced. If it
    fails the old ones stay. Meanwhile the answer is 'ready' (the old one). Use it only when no
    chunk depends on the pages of the old rendition.
    """
    row = (
        await conn.execute(select(R.path).where(R.document_id == document_id, R.format == fmt))
    ).first()
    if row is not None and not renew:
        return "ready", None
    try:
        processor_id = await registry.route_render(conn, ext, fmt)
    except NoProcessor as exc:
        return "failed", str(exc)
    priority = 1 if speculative else 0
    await conn.execute(
        insert(processor_jobs)
        .values(document_id=document_id, kind="render", processor_id=processor_id,
                rendition_format=fmt, priority=priority)
        .on_conflict_do_update(
            index_elements=[J.document_id, J.rendition_format],
            index_where=text("kind = 'render' AND status IN ('queued', 'running')"),
            set_={"priority": func.least(J.priority, priority)},
        )
    )
    return ("ready" if row is not None else "pending"), None


async def rendition(conn: AsyncConnection, document_id: str, fmt: str) -> Any:
    """The rendition row for the format (path, page_count) and the most recent render job for it
    (status, error)."""
    row = (
        await conn.execute(
            select(R.path, R.page_count).where(R.document_id == document_id, R.format == fmt)
        )
    ).first()
    job = (
        await conn.execute(
            select(J.status, J.error)
            .where(J.document_id == document_id, J.kind == "render", J.rendition_format == fmt)
            .order_by(J.id.desc())
            .limit(1)
        )
    ).first()
    return row, job


async def rendition_path(conn: AsyncConnection, document_id: str, fmt: str) -> str | None:
    row = (
        await conn.execute(
            select(R.path).where(R.document_id == document_id, R.format == fmt, R.path.is_not(None))
        )
    ).first()
    return row.path if row else None


async def note_pages(
    conn: AsyncConnection, document_id: str, fmt: str, path: str, page_count: int
) -> None:
    """Records the page count of an original that is already in `fmt`, as a rendition row that
    points at the original. The API calls it after counting the pages of a PDF original."""
    values = {"path": path, "page_count": page_count, "processor_id": None,
              "processor_version": None}
    stmt = insert(processor_renditions).values(document_id=document_id, format=fmt, **values)
    await conn.execute(
        stmt.on_conflict_do_update(index_elements=[R.document_id, R.format], set_=values)
    )


async def converter_changed(conn: AsyncConnection, document_id: str, fmt: str) -> bool:
    """Whether the last render job for the format failed and the converter's version has changed
    since, which makes the conversion worth another try.

    A failed job keeps the version it ran with (`processor_version`). After another failure on the
    same version this returns False, so the conversion is not retried in a loop.
    """
    row = (
        await conn.execute(
            select(J.status, J.processor_version, processors.c.version)
            .select_from(processor_jobs.outerjoin(processors, processors.c.id == J.processor_id))
            .where(J.document_id == document_id, J.kind == "render", J.rendition_format == fmt)
            .order_by(J.id.desc())
            .limit(1)
        )
    ).first()
    return (row is not None and row.status == "failed" and row.version is not None
            and row.processor_version != row.version)
