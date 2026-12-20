"""Reads txt and md files: takes the body without parsing and cuts it with split_pages.

Text files have no pages, so each chunk gets a page number estimated from its character position,
marked as an estimate (sergo_processor.page_numbers). With a single page, a long text would be
handled as one block by everything that reads a document page by page."""

import asyncio
import logging
from pathlib import Path

from sergo_processor.page_numbers import estimate_pages
from sergo_processor.processor import Chunks, Context, Page, Processor, SplitOptions, split_pages

log = logging.getLogger(__name__)

# If the file is not UTF-8, try CP949, which is common in Korean documents. If it is neither,
# replace the undecodable bytes and warn.
ENCODINGS = ("utf-8", "cp949")


class ReadText(Processor):
    id = "read-text.plain"
    version = "1.2"  # 1.2: estimated pages (chunk `page` changes). 1.1: page splitter by default
    name = "Plain text"
    description = "Reads the file as text (UTF-8, then CP949)."
    input_formats = ("txt", "md")
    options = SplitOptions

    async def run(self, ctx: Context) -> Chunks:
        body, warnings = await asyncio.to_thread(decode_file, ctx.source)
        return Chunks(estimate_pages(split_pages([Page(None, body)], ctx.options)), warnings)


def decode_file(path: Path) -> tuple[str, list[str]]:
    """Returns the file as text, CRLF line ends turned into LF, and a warning if bytes had to be
    replaced."""
    raw = path.read_bytes()
    for enc in ENCODINGS:
        try:
            return raw.decode(enc).replace("\r\n", "\n"), []
        except UnicodeDecodeError:
            continue
    log.warning("undecodable bytes; replacing")
    return raw.decode("utf-8", errors="replace").replace("\r\n", "\n"), [
        "Some bytes could not be decoded and were replaced"
    ]
