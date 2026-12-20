"""Walks a docx in document order and writes it as text close to Markdown, divided into sections at
headings. What is read and what is left out is listed in the package docstring."""

from dataclasses import dataclass, field

from docx.document import Document as DocxDocument
from docx.oxml.ns import qn

from processor_baseline.ooxml import escape_cell, markdown_table
from processor_baseline.read_docx.markup import (
    BR,
    CR,
    ENDNOTE_REF,
    FOOTNOTE_REF,
    NO_BREAK_HYPHEN,
    NOT_TEXT,
    NUM_PR,
    PTAB,
    SDT,
    SDT_CONTENT,
    TAB,
    TBL,
    TC,
    TEXT_BOX,
    TR,
    VAL,
    WRAPPERS,
    P,
    T,
    as_int,
    is_placeholder,
    is_toc,
    num_pr,
    unwrapped_children,
)
from processor_baseline.read_docx.notes import Notes
from processor_baseline.read_docx.numbering import Numbering, numbering_root
from processor_baseline.read_docx.styles import StyleFacts, Styles, heading_level
from sergo_processor.processor import Page

MARGINS = "Headers and footers"  # the heading of the section that holds them


@dataclass
class _Section:
    heading: str | None = None
    lines: list[str] = field(default_factory=list)
    body: bool = False  # has body text besides the heading


@dataclass
class _NumberedText:
    """A paragraph before any Markdown mark is put in front of it."""

    text: str = ""  # with its list number ("1.2 Terms"); "" for an empty paragraph or a TOC entry
    bullet: bool = False  # a bullet item, or an item of a list style without a number
    facts: StyleFacts | None = None
    boxes: list = field(default_factory=list)  # the text boxes anchored in the paragraph


@dataclass
class Paragraph:
    """A body paragraph as Markdown."""

    line: str  # the text boxes follow on their own lines; "" for an empty paragraph or a TOC entry
    level: int  # 1 to 6 for a heading, 0 for anything else
    text: str  # the text with its list number and without the Markdown mark: names a section


class DocxReader:
    """State kept while one document is read: the style table, the list counters, the note numbers
    and the note texts not emitted yet."""

    def __init__(self, document: DocxDocument):
        self.document = document
        part = document.part
        self.styles = Styles(part.styles.element)
        self.numbering = Numbering(numbering_root(part), self.styles)
        self.notes = Notes(part)

    def read(self) -> list[Page]:
        """Returns one Page per section (no page number, metadata.heading), then one for the headers
        and footers."""
        pages = [Page(None, "\n\n".join(s.lines), {"heading": s.heading} if s.heading else {})
                 for s in self.sections() if s.lines]
        margins = self.headers_and_footers()
        if margins:
            pages.append(Page(None, "\n\n".join(margins), {"heading": MARGINS}))
        return pages

    def sections(self) -> list[_Section]:
        """Reads the body into sections. A section starts at a heading paragraph."""
        sections = [_Section()]
        for block in self.blocks(self.document.element.body):
            if block.tag == P:
                paragraph = self.paragraph(block)
                if paragraph.level:
                    # Consecutive headings (chapter, then section) make one section, so no chunk
                    # holds only a heading. The section is named after the innermost heading.
                    if sections[-1].body:
                        sections.append(_Section())
                    sections[-1].heading = paragraph.text
                    sections[-1].lines.append(paragraph.line)
                    self.flush_notes(sections[-1])
                    continue
                line = paragraph.line
            else:
                line = self.table(block)
            if line:
                sections[-1].lines.append(line)
                sections[-1].body = True
            self.flush_notes(sections[-1])
        return sections

    def flush_notes(self, section: _Section) -> None:
        """Puts the texts of the notes cited since the last call at the end of the section."""
        notes = self.notes.take_pending()
        if notes:
            section.lines.append(notes)
            section.body = True

    def headers_and_footers(self) -> list[str]:
        """Returns the header and footer texts of every Word section, each labelled with what it is
        ("Header: …") and each distinct text once."""
        document = self.document
        seen: set[str] = set()
        out: list[str] = []
        for section in document.sections:
            parts = [("Header", section.header), ("Footer", section.footer)]
            if section.different_first_page_header_footer:
                parts += [("First-page header", section.first_page_header),
                          ("First-page footer", section.first_page_footer)]
            if document.settings.odd_and_even_pages_header_footer:
                parts += [("Even-page header", section.even_page_header),
                          ("Even-page footer", section.even_page_footer)]
            for label, part in parts:
                if part.is_linked_to_previous:
                    continue  # same as the previous section's: already handled
                text = self.plain_lines(part.part.element)
                if text and text not in seen:
                    seen.add(text)
                    out.append(f"{label}: {text}")
        return out

    def blocks(self, container):
        """Yields paragraphs and tables in document order. Descends into wrapper elements, and skips
        content controls that hold a table of contents or only placeholder text."""
        for child in container:
            if child.tag in (P, TBL):
                yield child
            elif child.tag == SDT:
                if not is_toc(child) and not is_placeholder(child):
                    content = child.find(SDT_CONTENT)
                    if content is not None:
                        yield from self.blocks(content)
            elif child.tag in WRAPPERS:
                yield from self.blocks(child)

    def plain_lines(self, container) -> str:
        """Returns the text inside a cell, header, note or text box: one line per block, with list
        numbers but without '#' or '- '."""
        lines = [self.plain_paragraph(b) if b.tag == P else self.table(b)
                 for b in self.blocks(container)]
        return "\n".join(x for x in lines if x)

    # Paragraphs

    def paragraph(self, p) -> Paragraph:
        """Reads a body paragraph: a heading gets '#', a bullet '- '."""
        numbered = self.numbered_text(p)
        level = heading_level(p, numbered.facts) if numbered.text else 0
        if level:
            line = f"{'#' * level} {numbered.text}"
        elif numbered.text and numbered.bullet:
            line = f"- {numbered.text}"
        else:
            line = numbered.text
        return Paragraph(self.with_boxes(line, numbered.boxes), level, numbered.text)

    def plain_paragraph(self, p) -> str:
        """Reads a paragraph inside a cell, header, note or text box: its text with its list number
        but without '#' or '- '."""
        numbered = self.numbered_text(p)
        return self.with_boxes(numbered.text, numbered.boxes)

    def numbered_text(self, p) -> _NumberedText:
        style_id, facts = self.styles.of(p)
        if facts is not None and facts.is_toc:
            # Headings already name their sections. A table of contents would only add a chunk that
            # matches every heading word.
            return _NumberedText()
        text, boxes = self.text(p)
        label = self.list_label(p, style_id, facts)  # empty paragraphs count too: Word numbers them
        if text and label not in (None, "", "-"):
            text = f"{label} {text}"
        bullet = label == "-" or (label is None and facts is not None and facts.is_list)
        return _NumberedText(text, bullet, facts, boxes)

    def with_boxes(self, line: str, boxes: list) -> str:
        """Returns the paragraph's line followed by the lines of its text boxes."""
        return "\n".join(filter(None, [line, *(self.plain_lines(b) for b in boxes)]))

    def text(self, p) -> tuple[str, list]:
        """Returns the paragraph's text and the text boxes in it. A note reference becomes "[^n]",
        and the note's text is queued until flush_notes."""
        out: list[str] = []
        boxes: list = []

        def walk(el):
            for child in el:
                tag = child.tag
                if not isinstance(tag, str) or tag in NOT_TEXT or tag == P:
                    continue  # comments and processing instructions have a function as tag
                if tag == T:
                    out.append(child.text or "")
                elif tag in (TAB, PTAB):
                    out.append("\t")
                elif tag == BR:
                    # Line breaks only. Page and column breaks are not text (same as python-docx).
                    out.append("\n" if child.get(qn("w:type")) in (None, "textWrapping") else "")
                elif tag == CR:
                    out.append("\n")
                elif tag == NO_BREAK_HYPHEN:
                    out.append("-")
                elif tag == TEXT_BOX:
                    boxes.append(child)
                elif tag in (FOOTNOTE_REF, ENDNOTE_REF):
                    kind = "footnote" if tag == FOOTNOTE_REF else "endnote"
                    out.append(self.notes.cite(kind, child.get(qn("w:id")), self.plain_lines))
                elif tag == SDT and is_placeholder(child):
                    continue
                else:
                    walk(child)

        walk(p)
        return "".join(out).strip(), boxes

    def list_label(self, p, style_id: str | None, facts: StyleFacts | None) -> str | None:
        """Finds the list and level the paragraph belongs to, counts it there and returns its label.
        None means not a list item, "" a level without a number, and "-" a bullet."""
        own = p.find(NUM_PR)
        mine = num_pr(own) if own is not None else None
        styled = facts.num if facts is not None else None
        if styled is None or styled[0] is None:
            styled = self.numbering.for_style(style_id) or styled
        if mine is not None and mine[0] is not None:
            num_id, ilvl = mine
        elif styled is not None and styled[0] is not None:
            # The list comes from the style, but a level written on the paragraph wins
            written = mine[1] if mine is not None else None
            num_id, ilvl = styled[0], written if written is not None else styled[1]
        else:
            return None
        return self.numbering.next_label(num_id, as_int(ilvl) or 0)

    # Tables

    def table(self, tbl) -> str:
        """Returns a Markdown table whose first row is the header. A vertical merge repeats the
        value of the cell above. A horizontal merge keeps the value in the first column only:
        repeating it sideways would put the same text in one row several times and only inflate it.
        Broken markup, such as a vertical merge with nothing above or a gridSpan that is not a
        number, is read the way it looks: the cell's own text, one column wide."""
        rows: list[list[str]] = []
        above: dict[int, str] = {}  # column → the text of the last cell that started there
        for tr in unwrapped_children(tbl, TR):
            cells = self.row(tr, above)
            if any(cells):
                rows.append(cells)
        return markdown_table(rows)

    def row(self, tr, above: dict[int, str]) -> list[str]:
        """Returns the texts of one row, one per grid column, and notes them in `above` for the
        vertical merges of the rows below."""
        col = _columns_before(tr)
        cells = [""] * col  # the row starts after the first column
        for tc in unwrapped_children(tr, TC):
            properties = tc.find(qn("w:tcPr"))
            if _continues_vertical_merge(properties) and col in above:
                text = above[col]
            else:
                text = above[col] = self.cell(tc)
            span = _grid_span(properties)
            cells += [text] + [""] * (span - 1)
            col += span
        return cells

    def cell(self, tc) -> str:
        """Returns one cell's text as a single line. A table inside the cell stays in the cell,
        flattened to "cell / cell; row"."""
        parts = [self.plain_paragraph(b) if b.tag == P else self.flat_table(b)
                 for b in self.blocks(tc)]
        return escape_cell(" ".join(" ".join(x for x in parts if x).split()))

    def flat_table(self, tbl) -> str:
        rows = []
        for tr in unwrapped_children(tbl, TR):
            cells = [c for c in (self.cell(tc) for tc in unwrapped_children(tr, TC)) if c]
            if cells:
                rows.append(" / ".join(cells))
        return "; ".join(rows)


def _columns_before(tr) -> int:
    """Returns how many grid columns the row skips before its first cell (gridBefore)."""
    before = tr.find(f"{qn('w:trPr')}/{qn('w:gridBefore')}")
    return max(0, as_int(before.get(VAL)) or 0) if before is not None else 0


def _grid_span(cell_properties) -> int:
    """Returns how many grid columns the cell covers."""
    span = cell_properties.find(qn("w:gridSpan")) if cell_properties is not None else None
    return max(1, as_int(span.get(VAL)) or 1) if span is not None else 1


def _continues_vertical_merge(cell_properties) -> bool:
    """Whether the cell is the continuation of a vertical merge, not its first cell."""
    merge = cell_properties.find(qn("w:vMerge")) if cell_properties is not None else None
    return merge is not None and merge.get(VAL) in (None, "continue")
