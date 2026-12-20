"""Renditions the console can show: asking for one, and saying whether it is there.

A rendition is a copy of the original in another format, made by a render job. Processing may
make one too (an Office file read through its PDF).
"""

from sqlalchemy import RowMapping

from sergo_processor import queue, registry
from sergo_processor.registry import NoProcessor

from ..core.errors import not_found
from ..processing import measure

# Rendition formats the console can show: for now only the PDF of an Office file.
FORMATS = ("pdf",)


def checked(fmt: str) -> str:
    """Returns the format, or answers not found for one that is never made."""
    if fmt not in FORMATS:
        raise not_found()
    return fmt


async def status(conn, document_id: str, fmt: str) -> dict:
    """Returns where the rendition stands, in the response shape."""
    found, pages, reason = await measure.rendition_status(conn, document_id, fmt)
    return {"status": found, "page_count": pages, "reason": reason}


async def ask(conn, row: RowMapping, fmt: str) -> dict:
    """Queues a render job when there is no rendition, and returns the status.

    A conversion that failed is tried again: this is what Try again in the document viewer and
    Convert again in Admin › Processors do.
    """
    current = await status(conn, row["id"], fmt)
    if current["status"] not in ("none", "failed", "queued"):
        return current
    try:
        ext = registry.format_of(row["name"], row["content_type"])
    except NoProcessor as exc:
        return {"status": "failed", "reason": str(exc)}
    if ext == fmt:
        return {"status": "failed", "reason": f"The original is already a {fmt.upper()}"}
    result, reason = await queue.request_rendition(conn, row["id"], ext, fmt)
    if result == "failed":
        return {"status": "failed", "reason": reason}
    return await status(conn, row["id"], fmt)
