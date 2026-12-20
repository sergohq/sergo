"""Reads a pptx into text close to Markdown, slide by slide. python-pptx opens the package
(relationships, layouts, notes) and each slide's shape tree is walked as lxml elements directly. No
PDF is involved. python-pptx's `slide.shapes` does not yield the shapes inside groups or inside
mc:AlternateContent, so this code descends into them itself.

One slide is one page (page = slide number). Hidden slides are read too and keep their place
(metadata.hidden): the PDF rendition also exports hidden slides (convert-office.libreoffice since
1.1), so page numbers agree with it. The title placeholder comes first, with '#'. The other shapes
follow by position: top to bottom, and left to right within a row. The paragraphs of a content
placeholder become a '- ' list, indented by level. Also read: shapes inside groups, the mc:Choice of
an mc:AlternateContent (an equation box, for example; mc:Fallback is a picture of the same thing),
tables (as Markdown: a vertical merge repeats its value, a horizontal merge keeps it in the first
column only), charts (title, series, categories and values as a table, with values in the chart's
number format), SmartArt (as a list), and the text in EMF and WMF pictures (a pasted Excel table,
the preview of an OLE object). Speaker notes follow the slide text under "Notes:", so they land in
the same chunk as the slide. Slide number and date placeholders are dropped. Text from footers,
layouts and masters (an organization name, a slogan) is emitted once, on the first slide that shows
it. The alt text of pictures is not read: most of it is auto-generated descriptions and file paths.

Whether a page has to be viewed in the original (metadata.view) is decided from its shapes: the
number of pictures, charts, SmartArt and shapes without text, and the length of the slide text.
Pictures on layouts and masters (logos, backgrounds) are not counted.

This module holds the processor. The rest of the package:

    opening   opens the file, or says why it cannot be opened
    deck      turns each slide into a Page: reading order, footers, notes, metadata
    slide     walks the shapes of one slide
    text      text bodies and tables
    charts    the data of a chart as a table
    smartart  the text of a SmartArt as a list
    metafile  the text in EMF and WMF pictures
    view      whether a slide has to be viewed in the original
    markup    the tag names the others look for
"""

import asyncio
from pathlib import Path

from processor_baseline import ooxml
from processor_baseline.read_pptx.deck import read_deck
from processor_baseline.read_pptx.opening import open_pptx
from sergo_processor.processor import (
    Chunks,
    Context,
    Page,
    Processor,
    SplitOptions,
    split_pages,
    version_with,
)

NO_TEXT = "No text in the slides — pictures only? Standard (AI) reads them"


class ReadPptx(Processor):
    id = "read-pptx.python-pptx"
    version = version_with("1.0", "python-pptx")
    name = "PowerPoint text"
    description = ("Reads slide text, tables, charts, SmartArt and speaker notes straight from the "
                   ".pptx. A slide is a page; hidden slides are kept.")
    input_formats = ("pptx",)
    options = SplitOptions

    async def run(self, ctx: Context) -> Chunks:
        pages = await asyncio.to_thread(extract, ctx.source)
        if not any(p.text.strip() for p in pages):
            return Chunks([], [NO_TEXT])  # not a failure: zero chunks ("No text" on screen)
        # Slides without text stay as empty pieces, so an agent still sees their view flag
        return Chunks(split_pages(pages, ctx.options, keep_empty=True))


def extract(path: Path) -> list[Page]:
    """Returns one Page per slide (page = slide number; metadata holds heading, hidden, view and the
    facts behind view).

    A file that opens can still make python-pptx fail while the slides are read. That is a Reject
    too, while a bug of ours is retried (ooxml.reject_if_from_library)."""
    presentation = open_pptx(path)
    try:
        return read_deck(presentation)
    except Exception as exc:
        ooxml.reject_if_from_library(exc, "PowerPoint", "pptx")
        raise
