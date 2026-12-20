"""The WordprocessingML names the docx reader looks for, and reading small values out of
elements."""

from docx.oxml.ns import qn

P, TBL, TR, TC = qn("w:p"), qn("w:tbl"), qn("w:tr"), qn("w:tc")
SDT, SDT_CONTENT, CUSTOM_XML = qn("w:sdt"), qn("w:sdtContent"), qn("w:customXml")
T, TAB, PTAB, BR, CR = qn("w:t"), qn("w:tab"), qn("w:ptab"), qn("w:br"), qn("w:cr")
NO_BREAK_HYPHEN, TEXT_BOX = qn("w:noBreakHyphen"), qn("w:txbxContent")
FOOTNOTE_REF, ENDNOTE_REF = qn("w:footnoteReference"), qn("w:endnoteReference")
PAGE_BREAK_MARK = qn("w:lastRenderedPageBreak")
VAL = qn("w:val")  # the attribute most elements keep their value in

# Paths from a paragraph (or a style) to its properties
P_STYLE = f"{qn('w:pPr')}/{qn('w:pStyle')}"
NUM_PR = f"{qn('w:pPr')}/{qn('w:numPr')}"
OUTLINE_LEVEL = f"{qn('w:pPr')}/{qn('w:outlineLvl')}"

_MC_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"
# Wrappers whose contents are read as they are: content controls, tracked insertions and moved-in
# text, tags, and the result of a simple field
WRAPPERS = {SDT, CUSTOM_XML, qn("w:ins"), qn("w:moveTo"), qn("w:smartTag"), qn("w:fldSimple")}
# Not text: properties, deleted text and the source of a move, field codes, and the legacy copy of a
# drawing (mc:Choice already holds the same text)
NOT_TEXT = {qn("w:pPr"), qn("w:rPr"), qn("w:sectPr"),
            qn("w:del"), qn("w:moveFrom"), qn("w:delText"), qn("w:instrText"), _MC_FALLBACK}


def as_int(value: str | None) -> int | None:
    """Returns the attribute value as a number, or None when it is missing or not a number."""
    return int(value) if value is not None and value.lstrip("-").isdigit() else None


def num_pr(el) -> tuple[str | None, str | None]:
    """Returns (numId, ilvl) of a numPr. A value that is not written is None (inherited from the
    style)."""
    num_id, ilvl = el.find(qn("w:numId")), el.find(qn("w:ilvl"))
    return (num_id.get(VAL) if num_id is not None else None,
            ilvl.get(VAL) if ilvl is not None else None)


def is_placeholder(sdt) -> bool:
    """Whether the content control is unfilled and shows only its placeholder text ("Click or tap
    here to enter text.")."""
    return sdt.find(f"{qn('w:sdtPr')}/{qn('w:showingPlcHdr')}") is not None


def is_toc(sdt) -> bool:
    """Whether the content control holds a table of contents."""
    gallery = sdt.find(f"{qn('w:sdtPr')}/{qn('w:docPartObj')}/{qn('w:docPartGallery')}")
    return gallery is not None and gallery.get(VAL) == "Table of Contents"


def unwrapped_children(parent, tag: str):
    """Yields the children with the given tag. Rows and cells can also come wrapped in content
    controls or customXml."""
    for child in parent:
        if child.tag == tag:
            yield child
        elif child.tag in (SDT, CUSTOM_XML):
            inner = child.find(SDT_CONTENT) if child.tag == SDT else child
            if inner is not None:
                yield from unwrapped_children(inner, tag)
