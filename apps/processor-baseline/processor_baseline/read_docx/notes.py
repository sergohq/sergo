"""Footnotes and endnotes of a docx. A reference becomes a mark, "[^1]" for a footnote and "[^e1]"
for an endnote, and the note's text becomes a "[^1]: text" line that the reader puts right after the
block that cites it. A note then stays in the same chunk as its reference when the text is cut."""

from collections.abc import Callable

from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml.ns import qn
from docx.oxml.parser import parse_xml

KINDS = ("footnote", "endnote")


class Notes:
    """The notes of one document: numbers them in order of first reference and keeps the lines that
    are not in the text yet."""

    def __init__(self, document_part):
        self.elements = {kind: _note_elements(document_part, kind) for kind in KINDS}
        self.marks: dict[tuple[str, str], str] = {}  # (kind, note id) → "1", "e1"
        self.pending: list[str] = []  # "[^1]: …" lines, emitted after the citing block

    def cite(self, kind: str, note_id: str | None, text_of: Callable[[object], str]) -> str:
        """Returns the mark of a note: [^1] for a footnote, [^e1] for an endnote, numbered in order
        of first reference. The first reference also queues the note's text in pending. `text_of`
        reads a note element into text (the reader's plain_lines)."""
        key = (kind, note_id or "")
        if key not in self.marks:
            n = sum(1 for k in self.marks if k[0] == kind) + 1
            self.marks[key] = f"{'' if kind == 'footnote' else 'e'}{n}"
            note = self.elements[kind].get(note_id)
            # One note is one line: paragraphs and line breaks become spaces
            body = " ".join(text_of(note).split()) if note is not None else ""
            if body:
                self.pending.append(f"[^{self.marks[key]}]: {body}")
        return f"[^{self.marks[key]}]"

    def take_pending(self) -> str:
        """Returns the queued note lines as one block ("" when there are none) and empties the
        queue."""
        block, self.pending = "\n".join(self.pending), []
        return block


def _note_elements(document_part, kind: str) -> dict:
    """Returns note id → element for footnotes or endnotes. Special notes such as separators
    (w:type) are left out. python-docx keeps this part as bytes only, so it is parsed here."""
    try:
        part = document_part.part_related_by(RT.FOOTNOTES if kind == "footnote" else RT.ENDNOTES)
    except KeyError:
        return {}
    root = parse_xml(part.blob)
    return {n.get(qn("w:id")): n for n in root.iter(qn(f"w:{kind}"))
            if n.get(qn("w:type")) in (None, "normal")}
