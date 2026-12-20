"""Page numbers for chunks from formats without pages: estimated first, then matched to the PDF
rendition when one exists.

A docx read directly, or a txt, has no pages. Without them the whole document is a single page,
and the console's chunk view and the MCP read_document tool have to handle a long document in one
piece. So two things are done.

    estimate_pages  while processing: a page proportional to the chunk's character offset, marked
                    with metadata.page_estimated. The page total is the one Word stored, unless it
                    is outside half to twice the total suggested by the character count (a value
                    not refreshed on save). Estimates are usually a few pages off the rendition
                    (24% of chunks land within one page), hence the marker
    match_pages     finds the words of each chunk's first line in the page texts of the rendition,
                    in order (97% of chunks in our samples). A chunk that is not found takes the
                    page of the chunk before it
    align_document  when a document has both chunks and a PDF rendition, sets the chunk pages to
                    the rendition's and removes the marker. Whichever of the process job and the
                    render job ends later calls it. Only metadata changes, so nothing is embedded
                    again
"""

import asyncio
import logging
import re
from dataclasses import replace

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from sergo_processor import pdf
from sergo_processor.split import Piece
from sergo_processor.storage import Store

log = logging.getLogger(__name__)

# Median characters of chunk text per PDF page over 115 sample documents (p10 961, p90 2,866).
CHARS_PER_PAGE = 1857
ESTIMATED = "page_estimated"
# With a smaller share of chunks found in the rendition, keep the estimates: the text differs or
# the PDF's text layer is broken.
MIN_FOUND = 0.5

_WORD = re.compile(r"\w+")
_NOTE_MARK = re.compile(r"\[\^e?\d+\]")


def estimate_pages(pieces: list[Piece], word_pages: int | None = None) -> list[Piece]:
    """Gives each piece an estimated page (from 1) and the marker. `word_pages` is the page total
    Word stored (docProps/app.xml). Without it the character count alone decides."""
    total = sum(len(p.text) for p in pieces)
    if not total:
        return pieces
    by_length = max(1, round(total / CHARS_PER_PAGE))
    pages = word_pages if word_pages and by_length / 2 <= word_pages <= by_length * 2 else by_length
    out, offset = [], 0
    for piece in pieces:
        page = min(pages, 1 + offset * pages // total)
        out.append(replace(piece, page=page, metadata={**piece.metadata, ESTIMATED: True}))
        offset += len(piece.text)
    return out


def match_pages(texts: list[str], page_texts: list[str]) -> list[int] | None:
    """The rendition page (from 1) of each chunk text. None when fewer than MIN_FOUND of the
    chunks that have words to look for are found. With a one-page rendition every chunk is on
    page 1, so even a document of a few words is matched."""
    if not texts:
        return None
    if len(page_texts) == 1:
        return [1] * len(texts)
    stream = _Stream([(w, n) for n, t in enumerate(page_texts, 1) for w in _words(t)])
    probes = [_probe(t) for t in texts]
    found = [stream.find(probe) if probe else None for probe in probes]
    probed = sum(probe is not None for probe in probes)
    if not probed or sum(p is not None for p in found) < MIN_FOUND * probed:
        return None
    first = next(p for p in found if p is not None)
    pages, last = [], first
    for p in found:
        last = p if p is not None else last
        pages.append(last)
    return pages


async def align_document(db: AsyncEngine, store: Store, document_id: str) -> int:
    """Replaces estimated chunk pages with the pages of the PDF rendition. Returns the number of
    chunks updated, 0 when there is no rendition or no estimated chunk.

    Chunks rewritten between the read and the update (reprocessed, so the text changed) are left
    alone: only rows whose id, text md5 and marker are unchanged are updated. The process job and
    the render job each call this after they end, so the later one sees both.
    """
    async with db.connect() as conn:
        key = (await conn.execute(text(
            "SELECT path FROM processor_renditions WHERE document_id = :d AND format = 'pdf'"),
            {"d": document_id})).scalar()
        rows = [] if key is None else (await conn.execute(text(
            "SELECT id, text, md5(text) AS fp FROM chunks "
            "WHERE document_id = :d AND metadata ? 'page_estimated' ORDER BY id"),
            {"d": document_id})).mappings().all()
    if not rows:
        return 0
    page_texts = await asyncio.to_thread(_page_texts, store, key)
    pages = match_pages([r["text"] for r in rows], page_texts)
    if pages is None:
        log.warning("document %s: too few chunks found in the PDF copy; pages stay estimated",
                    document_id)
        return 0
    async with db.begin() as conn:
        result = await conn.execute(text(
            "UPDATE chunks c SET metadata = (c.metadata - 'page_estimated') "
            "  || jsonb_build_object('page', u.page) "
            "FROM unnest(CAST(:ids AS text[]), CAST(:pages AS int[]), CAST(:fps AS text[])) "
            "  AS u(id, page, fp) "
            "WHERE c.id = u.id AND md5(c.text) = u.fp AND c.metadata ? 'page_estimated'"),
            {"ids": [r["id"] for r in rows], "pages": pages, "fps": [r["fp"] for r in rows]})
    log.info("document %s: matched %d chunks to the pages of its PDF copy", document_id,
             result.rowcount)
    return result.rowcount


def _page_texts(store: Store, key: str) -> list[str]:
    with store.local(key) as path:
        return pdf.page_texts(path)


def _words(s: str) -> list[str]:
    return _WORD.findall(s.lower())


def _probe(chunk: str) -> list[str] | None:
    """The words to look for: six words of the first line that has at least eight, skipping its
    first two (list numbers, '#' and table cells differ in the rendition). Without such a line,
    the first six words of the chunk, if it has at least four. Footnote lines and references are
    dropped, because the rendition puts them at the bottom of the page."""
    lines = [_NOTE_MARK.sub(" ", ln) for ln in chunk.splitlines() if not ln.startswith("[^")]
    for line in lines:
        found = _words(line)
        if len(found) >= 8:
            return found[2:8]
    found = _words(" ".join(lines))
    return found[:6] if len(found) >= 4 else None


class _Stream:
    """Finds a run of words in a sequence of (word, page). The search starts after the previous
    hit and falls back to the beginning."""

    def __init__(self, items: list[tuple[str, int]]):
        self.words = [w for w, _ in items]
        self.pages = [n for _, n in items]
        self.where: dict[str, list[int]] = {}
        for i, w in enumerate(self.words):
            self.where.setdefault(w, []).append(i)
        self.cursor = 0

    def find(self, seq: list[str]) -> int | None:
        for start in (self.cursor, 0):
            for i in self.where.get(seq[0], []):
                if i >= start and self.words[i:i + len(seq)] == seq:
                    self.cursor = i
                    return self.pages[i]
        return None
