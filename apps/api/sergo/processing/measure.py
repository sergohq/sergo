"""Measuring: the PDF page count that AI estimates are based on, and the state of the rendition.

A PDF original is counted here with PDFium (`sergo_processor.pdf`). For anything else this
requests a PDF rendition (a render job) and reads the count the converter recorded. A rendition
depends only on the original, so it is made once and reused.
"""

import asyncio

from sqlalchemy import RowMapping, select
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_processor import pdf, queue, registry
from sergo_processor.processor import Reject

from ..core import storage
from ..core.db import processors
from . import presets


def format_of(d: RowMapping) -> str | None:
    return presets.format_of(d["name"], d["content_type"])


CONVERTER_DOWN = "The PDF converter isn't running, so the pages can't be counted yet — ask an admin"


async def converter_alive(conn: AsyncConnection) -> bool:
    """Says whether any processor that converts to PDF (kind convert) is running.

    Without one, everything that waits for a rendition is stuck.
    """
    alive = await registry.alive(conn)
    return bool(alive) and bool((await conn.execute(
        select(processors.c.id)
        .where(processors.c.kind == "convert", processors.c.id.in_(alive)))).first())


async def rendition_status(conn: AsyncConnection, document_id: str,
                           fmt: str) -> tuple[str, int | None, str | None]:
    """Returns where the rendition stands: (status, page count, failure reason).

    The status is done, queued, running, failed or none.
    """
    row, job = await queue.rendition(conn, document_id, fmt)
    if row is not None:
        return "done", row.page_count, None
    if job is not None and job.status in ("queued", "running"):
        return job.status, None, None
    if job is not None and job.status == "failed":
        return "failed", None, f"Conversion to PDF failed: {job.error}"
    return "none", None, None


def _measured(status: str, pages: int | None = None, reason: str | None = None) -> dict:
    return {"status": status, "page_count": pages, "reason": reason}


async def _making(conn: AsyncConnection, status: str = "queued") -> dict:
    """Returns the result for a rendition in the making.

    When no converter is running the wait would never end, so the result says so.
    """
    return _measured(status, reason=None if await converter_alive(conn) else CONVERTER_DOWN)


async def measure_one(conn: AsyncConnection, d: RowMapping) -> dict:
    """Returns the PDF page count of a document, or how far measuring has come.

    A PDF original is counted here with PDFium. For anything else this requests a PDF rendition
    and reads the count the converter recorded.
    """
    fmt = format_of(d)
    status, pages, reason = await rendition_status(conn, d["id"], "pdf")
    if pages is not None:
        return _measured("done", pages)
    # The converter changed after the failure (a fixed version), so try once more. If that
    # version fails too, it stops at that failure. Retrying with the same version is up to the
    # person, with Try again on the open document
    if status == "failed" and await queue.converter_changed(conn, d["id"], "pdf"):
        status = "none"
    if fmt == "pdf" and status != "failed":
        pages = await asyncio.to_thread(_count_pdf, d["original_path"])
        if pages is None:
            return _measured("failed", reason="Couldn't count the pages of this PDF")
        await queue.note_pages(conn, d["id"], "pdf", d["original_path"], pages)
        return _measured("done", pages)
    if status == "done":  # the rendition exists but the converter could not count its pages
        return _measured("failed", reason="Couldn't count the pages of the PDF rendition")
    if status == "failed":
        return _measured("failed", reason=reason)
    if status in ("queued", "running"):
        return await _making(conn, status)
    if fmt is None:
        return _measured("failed", reason="Unknown file type")
    # Nobody is waiting for a measurement yet, so it queues behind the conversions that
    # processing or a screen is waiting for
    status, reason = await queue.request_rendition(conn, d["id"], fmt, "pdf", speculative=True)
    if status == "failed":
        return _measured("failed", reason=reason)
    return await _making(conn)


def _count_pdf(key: str) -> int | None:
    try:
        with storage.local(key) as path:
            return pdf.page_count(path)
    except (OSError, Reject):  # a broken or password-protected PDF fails to measure
        return None
