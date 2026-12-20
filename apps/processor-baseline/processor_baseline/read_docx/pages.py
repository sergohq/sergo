"""Page numbers for the chunks of a docx. A docx has no pages (the renderer decides them), so each
chunk gets an estimate: its character position within the page count Word recorded when it saved the
file (sergo_processor.page_numbers)."""

import re
from dataclasses import replace

from docx.document import Document as DocxDocument

from processor_baseline.read_docx.markup import PAGE_BREAK_MARK, TEXT_BOX, TR
from processor_baseline.read_docx.reader import MARGINS
from sergo_processor.page_numbers import estimate_pages
from sergo_processor.processor import Piece


def with_estimated_pages(pieces: list[Piece], recorded_pages: int | None) -> list[Piece]:
    """Adds estimated pages to the body pieces. The headers-and-footers section is text that repeats
    on every page, so it goes on the last page of the body, where it reads as the end of the
    document."""
    body = estimate_pages([p for p in pieces if p.metadata.get("heading") != MARGINS],
                          recorded_pages)
    last = body[-1].page if body else 1
    margins = [p for p in pieces if p.metadata.get("heading") == MARGINS]
    return body + [replace(p, page=last) for p in estimate_pages(margins)]


def recorded_page_count(document: DocxDocument) -> int | None:
    """Returns the page count Word recorded when it saved the file: Pages in docProps/app.xml, or,
    when that is 1 or less, the number of page break marks (lastRenderedPageBreak) plus 1. The value
    can be stale, so estimate_pages checks it against the character count."""
    parts = document.part.package.iter_parts()
    app = next((p for p in parts if p.partname == "/docProps/app.xml"), None)
    found = re.search(rb"<Pages>(\d+)</Pages>", app.blob) if app is not None else None
    if found and int(found.group(1)) > 1:
        return int(found.group(1))
    marks = _page_break_marks(document)
    return marks + 1 if marks else None


def _page_break_marks(document: DocxDocument) -> int:
    """Counts the page breaks Word marked in the body. When a table row crosses a page every cell
    carries a mark, so a row counts once. Marks inside text boxes are skipped."""
    rows, marks = set(), 0
    for el in document.element.body.iter(PAGE_BREAK_MARK):
        ancestors = list(el.iterancestors())
        if any(a.tag == TEXT_BOX for a in ancestors):
            continue
        row = next((a for a in ancestors if a.tag == TR), None)
        if row is not None:
            if row in rows:
                continue
            rows.add(row)
        marks += 1
    return marks
