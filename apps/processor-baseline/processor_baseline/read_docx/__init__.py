"""Reads a docx into text close to Markdown. python-docx opens the package (relationships, styles,
sections) and the body is walked as lxml elements directly. No PDF is involved.

Body paragraphs and tables are read in document order. Text inside wrapper elements (content
controls, tracked insertions, smartTag) is read. Deleted text, field codes and the legacy copy of a
drawing (mc:Fallback) are not. Headings (the Title and Heading N styles, or an outline level) get
'#'. List items get the number Word draws ("1.2", "(a)", counted from numbering.xml) and bullets get
'- '. Tables become Markdown tables: a vertical merge repeats its value so every row keeps its
context, and a horizontal merge puts the value in the first column only. A table inside a cell is
flattened into that cell's text, and a text box becomes lines after the paragraph it is anchored to.
Footnotes and endnotes leave "[^1]" at the reference and "[^1]: text" right after that paragraph, so
a note stays in the same chunk as its reference when the text is cut. Tables of contents (TOC styles
and TOC content controls) and the placeholder text of unfilled content controls are skipped.
Comments and text inside pictures are not read.

Headers and footers go into one "Headers and footers" section after the body: those of every Word
section, first-page and even-page ones included, except the ones linked to the previous section, and
each distinct text once. They hold things the body does not, such as a document number or a company
name, so the document can be found by those too.

A docx has no pages (the renderer decides them). The text is divided into sections at headings, so
that no chunk crosses a section and the first chunk of a section starts with its heading. A chunk's
metadata.heading carries the heading of its section (text before the first heading has none). A
chunk's page is an estimate: proportional to its character position within the page count Word
recorded, and marked with metadata.page_estimated (sergo_processor.page_numbers). Once a PDF
rendition exists, the page in that rendition replaces the estimate.

This module holds the processor. The rest of the package:

    opening    opens the file, or says why it cannot be opened
    reader     walks the body: sections, paragraphs, tables, headers and footers
    styles     paragraph styles, and which of them make a heading
    numbering  list numbers, counted the way Word counts them
    notes      footnotes and endnotes
    pages      the estimated page of each chunk
    markup     the tag names the others look for
"""

import asyncio
from pathlib import Path

from processor_baseline import ooxml
from processor_baseline.read_docx.opening import open_docx
from processor_baseline.read_docx.pages import recorded_page_count, with_estimated_pages
from processor_baseline.read_docx.reader import DocxReader
from sergo_processor.processor import (
    Chunks,
    Context,
    Page,
    Processor,
    SplitOptions,
    split_pages,
    version_with,
)

NO_TEXT = "No text in the document — pictures only? Standard (AI) reads them"


class ReadDocx(Processor):
    id = "read-docx.python-docx"
    # 1.4: estimated pages (chunk `page`). 1.3: wrapper elements, text boxes, footnotes, list
    # numbers, tables of contents, merged cells
    version = version_with("1.4", "python-docx")
    name = "Word text"
    description = ("Reads paragraphs, headings, numbered lists, tables, text boxes, footnotes, "
                   "headers and footers straight from the .docx. Page numbers are estimates until "
                   "they are matched to the file's PDF copy.")
    input_formats = ("docx",)
    options = SplitOptions

    async def run(self, ctx: Context) -> Chunks:
        sections, recorded_pages = await asyncio.to_thread(_sections_and_page_count, ctx.source)
        if not sections:
            return Chunks([], [NO_TEXT])  # not a failure: zero chunks ("No text" on screen)
        return Chunks(with_estimated_pages(split_pages(sections, ctx.options), recorded_pages))


def extract(path: Path) -> list[Page]:
    """Returns one Page per section (no page number, metadata.heading). A section starts at a
    heading paragraph."""
    return _sections_and_page_count(path)[0]


def _sections_and_page_count(path: Path) -> tuple[list[Page], int | None]:
    """Returns (sections, the page count Word recorded).

    A file that opens can still make python-docx fail while the body is read (a Word section whose
    header relationship is missing, for example). That is a Reject too, while a bug of ours is
    retried (ooxml.reject_if_from_library). Tables are read without python-docx, so a broken merge
    marker does not cost the whole file."""
    document = open_docx(path)
    try:
        return DocxReader(document).read(), recorded_page_count(document)
    except Exception as exc:
        ooxml.reject_if_from_library(exc, "Word", "docx")
        raise
