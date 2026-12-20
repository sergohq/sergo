"""Reads a PDF into page texts. Takes the text layer as it is, through PDFium. There is no OCR.

Extraction is CPU work done in C, so it runs off the event loop with asyncio.to_thread. The loop
stays free to extend the lease and send the heartbeat.
"""

import asyncio
import logging
from pathlib import Path

from processor_baseline.textcheck import looks_broken
from sergo_processor import page_view, pdf
from sergo_processor.processor import (
    Chunks,
    Context,
    Page,
    Processor,
    SplitOptions,
    split_pages,
    version_with,
)

log = logging.getLogger(__name__)


NO_TEXT_SCAN = "No text layer — a scanned PDF? Standard (AI) reads scans"
NO_TEXT = "No text in the file"
BROKEN_ALL = ("The text layer is broken (the font has no character map) — "
              "Standard (AI) reads the page picture")


class ReadPdf(Processor):
    id = "read-pdf.pypdfium2"
    version = version_with("1.2", "pypdfium2")  # 1.2: page splitter by default (different chunks)
    name = "PDF text layer"
    description = "Reads the text already in the PDF. No OCR — scanned pages come out empty."
    input_formats = ("pdf",)
    options = SplitOptions

    async def run(self, ctx: Context) -> Chunks:
        pages = await asyncio.to_thread(extract, ctx.source)
        written = [p for p in pages if p.text.strip()]
        if not written:
            # A scan or an image-only PDF is not a failure: the job ends with zero chunks ("No
            # text" on screen) and a warning that says why. "Scanned" would be the wrong word for
            # the PDF rendition of an office file, so that case gets a different message.
            scanned = Path(ctx.document.name).suffix.lower() == ".pdf"
            return Chunks([], [NO_TEXT_SCAN if scanned else NO_TEXT])
        # Pages whose text layer is broken. If every page is broken there is nothing to keep. If
        # only some are, keep the text and warn. A broken page is not dropped, because good text
        # can sit among the broken characters (only a stamp or a watermark is broken).
        broken = [p for p in written if looks_broken(p.text)]
        if len(broken) == len(written):
            return Chunks([], [BROKEN_ALL])
        warnings = []
        if len(written) < len(pages):
            warnings.append(f"{len(pages) - len(written)} of {len(pages)} pages have no text")
        if broken:
            warnings.append(f"{len(broken)} of {len(pages)} pages have text that looks broken"
                            " — Standard (AI) reads the page picture instead")
        # Pages without text stay as empty pieces, so an agent still sees their view flag.
        return Chunks(split_pages(pages, ctx.options, keep_empty=True), warnings)


def extract(path: Path) -> list[Page]:
    """Returns one Page per page: its text layer, and in the metadata whether the page has to be
    viewed in the original (view). Only the text layer is read here, so pages with many table or
    chart lines are flagged too (text_layer_only in needs_view)."""
    pages = []
    for n, (text, profile) in enumerate(pdf.page_texts_and_profiles(path), 1):
        chars = len(text.strip())
        # needs_view decides for pages without text (a page with nothing on it is not flagged)
        view = bool(chars) and looks_broken(text)
        view = view or page_view.needs_view(chars, profile, text_layer_only=True)
        pages.append(Page(n, text, page_view.page_metadata(chars, profile, view)))
    log.info("extracted %d pages, %d without text, %d to view", len(pages),
             sum(1 for p in pages if not p.text.strip()),
             sum(1 for p in pages if p.metadata["view"]))
    return pages
