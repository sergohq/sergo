"""The text of DrawingML text bodies and tables: paragraphs as lines or a '- ' list, and a table as
a Markdown table."""

from processor_baseline.ooxml import escape_cell, markdown_table
from processor_baseline.read_pptx.markup import tag


def plain_text(el) -> str:
    """Returns all the text under an element, its runs joined by spaces. "" for None."""
    return " ".join(t.text or "" for t in el.iter(tag("a:t"))).strip() if el is not None else ""


def paragraph_lines(body, bulleted: bool) -> list[str]:
    """Returns the paragraphs of a text body that have text, one line each. With `bulleted` a
    paragraph becomes a '- ' item, indented by its level, unless it turns its bullet off."""
    lines = []
    for p in body.iter(tag("a:p")):
        text = _run_text(p).replace("\x0b", "\n").strip()
        if not text:
            continue
        ppr = p.find(tag("a:pPr"))
        level = int(ppr.get("lvl", 0)) if ppr is not None else 0
        if bulleted and not (ppr is not None and ppr.find(tag("a:buNone")) is not None):
            text = "  " * level + "- " + text.replace("\n", " ")
        lines.append(text)
    return lines


def table_text(table) -> str:
    """Returns a Markdown table whose first row is the header. A vertical merge repeats its value
    (context for every row) and a horizontal merge keeps it in the first column only, the same as
    read_docx."""
    rows: list[list[str]] = []
    above: dict[int, str] = {}  # column → the text of the last cell that started there
    for tr in table.iter(tag("a:tr")):
        row = []
        for i, tc in enumerate(tr.findall(tag("a:tc"))):
            if tc.get("vMerge") in ("1", "true"):
                row.append(above.get(i, ""))
            elif tc.get("hMerge") in ("1", "true"):
                row.append("")
            else:
                row.append(_cell_text(tc))
                above[i] = row[-1]
        if any(c.strip() for c in row):
            rows.append([escape_cell(c) for c in row])
    return markdown_table(rows)


def _cell_text(tc) -> str:
    body = tc.find(tag("a:txBody"))
    if body is None:
        return ""
    return " ".join(_run_text(p).replace("\x0b", " ").replace("\n", " ").strip()
                    for p in body.iter(tag("a:p"))).strip()


def _run_text(p) -> str:
    """Returns the text of one paragraph: its runs and fields, with line breaks as newlines."""
    out = []
    for el in p:
        if el.tag in (tag("a:r"), tag("a:fld")):
            t = el.find(tag("a:t"))
            out.append(t.text or "" if t is not None else "")
        elif el.tag == tag("a:br"):
            out.append("\n")
    return "".join(out)
