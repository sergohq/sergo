"""Reads a presentation slide by slide into Pages: orders the text of each slide, adds the footer,
layout and master text the first time it shows, the speaker notes, and the page metadata."""

import logging

from processor_baseline.read_pptx.markup import placeholder, tag
from processor_baseline.read_pptx.slide import Block, SlideReader
from processor_baseline.read_pptx.text import paragraph_lines
from processor_baseline.read_pptx.view import view_metadata
from sergo_processor.processor import Page

log = logging.getLogger(__name__)

_OFF = ("0", "false")  # how a boolean attribute says no
# Placeholders of a notes page that are not the notes: the slide image, slide number, header,
# footer and date
_NOT_NOTES = ("sldNum", "sldImg", "hdr", "ftr", "dt")


def read_deck(prs) -> list[Page]:
    """Returns one Page per slide (page = slide number; metadata holds heading, hidden, view and the
    facts behind view)."""
    width, height = int(prs.slide_width or 0), int(prs.slide_height or 0)
    pages: list[Page] = []
    seen: set[str] = set()  # footer and layout texts already emitted
    for n, slide in enumerate(_slides(prs), 1):
        if slide is None:  # listed but its part is missing: an empty page, as in LibreOffice
            pages.append(Page(n, "", {"chars": 0, "view": False}))
        else:
            pages.append(_page(n, slide, width, height, seen))
    log.info("read %d slides, %d hidden, %d to view", len(pages),
             sum(p.metadata.get("hidden", False) for p in pages),
             sum(p.metadata.get("view", False) for p in pages))
    return pages


def _slides(prs):
    """Yields the slides in the order of presentation.xml. python-pptx's prs.slides looks up every
    slide part and renames them when it is created, so one missing part stops the whole deck with a
    KeyError. Here a missing slide is yielded as None."""
    ids = prs._element.sldIdLst
    for sld_id in [] if ids is None else ids.sldId_lst:
        try:
            yield prs.part.related_slide(sld_id.rId)
        except KeyError:
            yield None


def _page(n: int, slide, width: int, height: int, seen: set[str]) -> Page:
    """Returns the Page of slide n. `seen` holds the footer and template texts earlier slides have
    emitted, and gets the ones this slide adds."""
    hidden = slide._element.get("show") in _OFF
    content = SlideReader(slide, width, height).read()
    blocks = _in_reading_order(content.blocks, height)
    text = "\n\n".join(b.text for b in blocks if b.text.strip())
    fresh = [t for t in (*content.footers, *_template_text(slide)) if t.strip() and t not in seen]
    seen.update(fresh)
    if fresh:
        text = "\n\n".join(x for x in (text, "\n".join(fresh)) if x)
    meta = view_metadata(content, len(text))
    notes = speaker_notes(slide)
    if notes:
        text = f"{text}\n\nNotes:\n{notes}" if text else f"Notes:\n{notes}"
    title = next((b.text.removeprefix("# ").strip() for b in blocks if b.title), "")
    if title:
        meta = {"heading": title, **meta}
    if hidden:
        meta["hidden"] = True
    return Page(n, text, meta)


def _in_reading_order(blocks: list[Block], slide_height: int) -> list[Block]:
    """Returns the title first, then the other blocks top to bottom, and left to right within a row.
    Tops within the same twentieth of the slide height count as one row."""
    row_height = max(1, slide_height // 20)
    return sorted(blocks, key=lambda b: (not b.title, b.top // row_height, b.left))


def _template_text(slide) -> list[str]:
    """Returns the layout and master text drawn on this slide: their shapes that are not
    placeholders. With showMasterSp="0" the shapes of the level above are not drawn."""
    if slide._element.get("showMasterSp") in _OFF:
        return []
    try:
        layout = slide.slide_layout
    except Exception:  # noqa: BLE001  # the slide has no layout relationship
        return []
    sources = [layout]
    if layout._element.get("showMasterSp") not in _OFF:
        try:
            sources.append(layout.slide_master)
        except KeyError:  # the layout has no master relationship
            pass
    out = []
    for source in sources:
        for sp in source._element.iter(tag("p:sp")):
            body = sp.find(tag("p:txBody"))
            if placeholder(sp) is None and body is not None:
                out.append(" ".join(paragraph_lines(body, bulleted=False)))
    return out


def speaker_notes(slide) -> str:
    """Returns the speaker notes, without the slide image, slide number, header, footer and date
    placeholders."""
    if not slide.has_notes_slide:
        return ""
    lines = []
    for sp in slide.notes_slide._element.iter(tag("p:sp")):
        ph = placeholder(sp)
        if ph is not None and ph.get("type") in _NOT_NOTES:
            continue
        body = sp.find(tag("p:txBody"))
        if body is not None:
            lines += paragraph_lines(body, bulleted=False)
    return "\n".join(lines)
