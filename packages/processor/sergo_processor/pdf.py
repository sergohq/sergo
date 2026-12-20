"""The one place that opens PDFs, with PDFium (pypdfium2). It turns open errors into Reject and
serializes every PDFium call behind one lock.

Processors (text, single-page PDFs, page images) and the API (page counts, page images for agents)
both use it. It lives in this package so the locking rule exists in one place.

PDFium is not thread-safe: two threads must not call it at the same time, even for different
documents (pypdfium2 docs, "Incompatibility with Threading"). Sync work runs through
asyncio.to_thread with several slots and requests at once, so each function here opens, uses and
closes the document while holding LOCK. No PDFium object leaves this module. An object dropped
elsewhere could be closed by the garbage collector on another thread, outside the lock.
"""

import io
import math
import os
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

from sergo_processor.processor import Reject

LOCK = threading.Lock()

# Limits for reads that walk a whole document (text, profiles). They run under LOCK, so one PDF
# with too many pages or very slow pages would hold up all other PDF work in the process. Beyond
# a limit the file is rejected.
MAX_PAGES = int(os.environ.get("SERGO_PDF_MAX_PAGES") or 5000)
MAX_SECONDS = float(os.environ.get("SERGO_PDF_MAX_SECONDS") or 300)
# Objects counted per page at most. Far above the MANY_PATHS threshold, so the verdict is the
# same, and a page with hundreds of thousands of objects does not take long.
MAX_OBJECTS = 20_000


@contextmanager
def _opened(path: Path) -> Iterator[pdfium.PdfDocument]:
    """Opens the document under LOCK and closes it on exit, along with its pages and text pages.

    Any failure to open is a Reject, since retrying gives the same result. The message is written
    for a person. The library's own text goes into `detail`, and the original exception is
    chained.
    """
    if path.stat().st_size == 0:
        raise Reject("The file is empty")
    with LOCK:
        try:
            doc = pdfium.PdfDocument(path)
        except Exception as exc:
            code = getattr(exc, "err_code", None)
            message = ("The PDF is password-protected" if code == pdfium_c.FPDF_ERR_PASSWORD
                       else "Can't open this PDF — it may be damaged" if code == pdfium_c.FPDF_ERR_FORMAT
                       else "Can't open this PDF")
            raise Reject(message, detail=f"{type(exc).__name__}: {exc}") from exc
        try:
            yield doc
        finally:
            doc.close()


def _text(page: pdfium.PdfPage) -> str:
    # PDFium returns \r\n line breaks. The splitter expects \n.
    return page.get_textpage().get_text_bounded().replace("\r\n", "\n")


def _each_page(doc: pdfium.PdfDocument) -> Iterator[pdfium.PdfPage]:
    """The pages, for a read of the whole document. Enforces the page and time limits."""
    count = len(doc)
    if count > MAX_PAGES:
        raise Reject(f"The PDF has {count:,} pages — the limit is {MAX_PAGES:,}")
    end = time.monotonic() + MAX_SECONDS
    for n, page in enumerate(doc, 1):
        if time.monotonic() > end:
            raise Reject(f"Reading the PDF took longer than {MAX_SECONDS:g} seconds",
                         detail=f"stopped at page {n} of {count}")
        yield page


def page_texts(path: Path) -> list[str]:
    """The text layer of each page. An empty string for a page without text."""
    with _opened(path) as doc:
        return [_text(page) for page in _each_page(doc)]


@dataclass(frozen=True)
class PageProfile:
    """How much of a page is pictures and lines: the input for deciding whether the page has to
    be viewed (needs_view).

    `figure` is the share of the page area covered by image objects (0 to 1; overlaps add up and
    are capped at 1). `paths` is the number of vector path objects (table rules, charts, shapes).
    `objects` is the number of drawn objects (text, paths, images, shadings): 0 means a blank
    page, and None means they were not counted, which is not treated as blank. Counting stops at
    MAX_OBJECTS.
    """

    images: int
    figure: float
    paths: int
    objects: int | None = None

    @property
    def blank(self) -> bool:
        return self.objects == 0


def _profile(page: pdfium.PdfPage) -> PageProfile:
    w, h = page.get_size()
    area = w * h or 1.0
    images = paths = objects = 0
    covered = 0.0
    # max_depth descends into form XObjects, where images often are.
    for seen, obj in enumerate(page.get_objects(max_depth=15)):
        if seen >= MAX_OBJECTS:
            break
        if obj.type != pdfium_c.FPDF_PAGEOBJ_FORM:
            objects += 1  # a form is only a container: count what is inside it
        if obj.type == pdfium_c.FPDF_PAGEOBJ_IMAGE:
            images += 1
            left, bottom, right, top = obj.get_bounds()
            left, right = max(0.0, left), min(w, right)
            bottom, top = max(0.0, bottom), min(h, top)
            if right > left and top > bottom:
                covered += (right - left) * (top - bottom) / area
        elif obj.type == pdfium_c.FPDF_PAGEOBJ_PATH:
            paths += 1
    return PageProfile(images, min(covered, 1.0), paths, objects)


def page_texts_and_profiles(path: Path) -> list[tuple[str, PageProfile]]:
    """(text layer, profile) for each page, in a single pass."""
    with _opened(path) as doc:
        return [(_text(page), _profile(page)) for page in _each_page(doc)]


def page_profiles(path: Path) -> list[PageProfile]:
    with _opened(path) as doc:
        return [_profile(page) for page in _each_page(doc)]


def page_text(path: Path, n: int) -> str:
    with _opened(path) as doc:
        return _text(doc[n - 1])


def page_count(path: Path) -> int:
    with _opened(path) as doc:
        return len(doc)


def page_pdf(path: Path, n: int) -> bytes:
    """A PDF holding only page `n`, built in memory. The source file is not modified."""
    with _opened(path) as doc:
        one = pdfium.PdfDocument.new()
        try:
            one.import_pages(doc, [n - 1])
            out = io.BytesIO()
            one.save(out)
            return out.getvalue()
        finally:
            one.close()


def page_png(path: Path, n: int, dpi: int, max_side: int) -> bytes:
    """Page `n` as a PNG. Scaled down only when the longer side would exceed `max_side`. A small
    page is never scaled up."""
    with _opened(path) as doc:
        page = doc[n - 1]
        long = max(page.get_size())
        scale = dpi / 72
        if math.ceil(long * scale) > max_side:
            # pypdfium2 rounds pixel counts up. Shave off a little so a rounding error cannot
            # make the side one pixel over max_side.
            scale = (max_side - 1e-6) / long
        bitmap = page.render(scale=scale)
        try:
            out = io.BytesIO()
            bitmap.to_pil().save(out, "PNG")  # to_pil borrows the bitmap's buffer: save first
            return out.getvalue()
        finally:
            bitmap.close()
