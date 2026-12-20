"""Page view: one PDF page as a picture or as a one-page PDF, for agents and the console.

Pages are drawn from the original when it is a PDF, otherwise from its PDF rendition.
"""

import asyncio

from sqlalchemy import RowMapping

from sergo_processor import pdf, queue
from sergo_processor.processor import Reject

from ..access.enforcement import audit
from ..access.principal import Principal
from ..core import storage
from ..core.errors import ApiError, not_found
from ..processing import measure

# Picture size: lower than for transcription (200 dpi). Enough for a model to read, and one
# tool result stays within a few hundred KB.
VIEW_DPI = 110
VIEW_MAX_SIDE = 1568
FORMATS = {"png": "image/png", "pdf": "application/pdf"}


async def source(conn, row: RowMapping) -> str | None:
    """Returns the storage key of the PDF to draw pages from.

    That is the original when it is a PDF, otherwise the PDF rendition. None when there is none.
    """
    if measure.format_of(row) == "pdf":
        return row["original_path"]
    return await queue.rendition_path(conn, row["id"], "pdf")


def _page_bytes(key: str, n: int, fmt: str) -> tuple[bytes, int]:
    """Returns page `n` in `fmt`, along with the page count."""
    with storage.local(key) as path:
        count = pdf.page_count(path)
        if not 1 <= n <= count:
            raise ApiError(422, "page_out_of_range",
                           f"This document has {count} page{'s' if count != 1 else ''}")
        data = pdf.page_png(path, n, VIEW_DPI, VIEW_MAX_SIDE) if fmt == "png" else pdf.page_pdf(path, n)
    return data, count


async def render(conn, p: Principal, row: RowMapping, n: int, fmt: str) -> tuple[bytes, int]:
    """Renders one page as a picture (png) or as a one-page PDF.

    Content of the original goes out, so it is audited like a read of the original. A document
    without a PDF answers 404: `page_view_pending` while one is being made (for a docx under
    Basic it is made at low priority during processing), otherwise `no_page_view` (txt, or an
    installation without a converter). The rendition is not requested from here: keys are
    read-only, and a conversion has to wait for libreoffice, so it would not finish within the
    request.
    """
    if fmt not in FORMATS:
        raise not_found()
    key = await source(conn, row)
    if key is None:
        status, _, _ = await measure.rendition_status(conn, row["id"], "pdf")
        if status in ("queued", "running"):
            raise ApiError(404, "page_view_pending",
                           "The PDF copy of this file is still being made — try again in a few "
                           "minutes. Until then its page numbers are estimates.")
        raise ApiError(404, "no_page_view",
                       "No page view for this file — it has no PDF copy. "
                       "A person can make one in the console (Make a PDF copy).")
    action = "page viewed" if p.kind != "key" or p.via == "api" else f"{p.via} page viewed"
    await audit(conn, p, action, f"{row['name']} (page {n}, {fmt})", p.end_user)
    try:
        return await asyncio.to_thread(_page_bytes, key, n, fmt)
    except Reject as exc:  # a PDF that cannot be opened: same wording as the processor
        raise ApiError(422, "bad_pdf", str(exc)) from exc
