"""The shared splitter: turns page texts into chunks. There are two methods (SplitOptions.splitter).

- page: one page is one chunk. Only a page over the token cap is split, at the best boundary
  available: before a heading, then a blank line, a table row, a sentence end, a line, a
  character. Chunks aim for an even share of what is left, not for filling the cap and leaving a
  small tail, because a tail chunk has little content and scores erratically in search. A table
  split by rows repeats its header row in each chunk, and a short block that is only a heading is
  attached to the block after it.
- window: fixed-size character windows with an overlap. A window ends at a line break or space
  found by backing up from its end, or at the character count if there is none.

Either way a chunk never crosses a page. Each chunk needs one page to cite, and a page boundary is
usually a boundary of meaning as well.
"""

import itertools
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cache
from typing import Literal

import tiktoken
from pydantic import BaseModel, Field

# The tokenizer of the page splitter. Every embedder counts differently, so this is only an
# estimate and one encoding is fixed. Changing it changes the chunks, so bump the version of the
# processors that use it.
ENCODING = "o200k_base"
SEP = "\n\n"
# A heading block shorter than this is attached to the block after it.
HEADING_ONLY_TOKENS = 48
_SENT_END = re.compile(r"(?<=[.?!。])\s+")
_TABLE_RULE = re.compile(r"^\|(\s*:?-{3,}:?\s*\|)+$")


class SplitOptions(BaseModel):
    """Base of the options model of processors that use split_pages(), so the console form shows
    the shared options along with their own."""

    splitter: Literal["page", "window"] = Field(
        "page", description="page: a page is one chunk, split at headings, paragraphs, table rows "
        "and sentences only when it is over the token cap. window: fixed-size character windows")
    chunk_tokens: int = Field(512, ge=64, le=8000, description="Max tokens per chunk (page)")
    chunk_size: int = Field(1200, ge=200, description="Max characters per chunk (window)")
    overlap: int = Field(100, ge=0, description="Characters shared by neighbouring chunks (window)")


@dataclass(frozen=True)
class Page:
    """`page` is the page number as the original shows it, or None for formats without pages
    (docx, for example). A chunk never crosses a Page even then, so a Page can stand for a
    section. `metadata` is copied to every chunk made from the Page. A section title (`heading`)
    is shown where the page number would be."""

    page: int | None
    text: str
    metadata: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Piece:
    """A chunk to be: text and page number. `output` adds the id and title."""

    text: str
    page: int | None = None
    metadata: dict = field(default_factory=dict)


def split_pages(pages: list[Page], options: SplitOptions, keep_empty: bool = False) -> list[Piece]:
    """Splits each page into pieces.

    With `keep_empty`, a page without text still yields one empty piece that carries the page's
    metadata, such as the flag that the page has to be viewed. Empty pieces are not indexed
    (output.to_chunks marks them to be skipped).
    """
    split: Callable[[str], list[str]]
    if options.splitter == "page":
        split = PageSplitter(options.chunk_tokens).split
    else:
        size, overlap = options.chunk_size, min(options.overlap, options.chunk_size - 1)
        split = lambda text: _window(text, size, overlap)
    pieces: list[Piece] = []
    for page in pages:
        text = page.text.strip()
        if not text:
            if keep_empty and page.page is not None:
                pieces.append(Piece("", page.page, dict(page.metadata)))
            continue
        pieces += [Piece(t, page.page, dict(page.metadata)) for t in split(text)]
    return pieces


# ── window ──────────────────────────────────────────────────


def _window(text: str, size: int, overlap: int) -> list[str]:
    out: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            end = _soft_break(text, start, end)
        piece = text[start:end].strip()
        if piece:
            out.append(piece)
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return out


def _soft_break(text: str, start: int, end: int) -> int:
    """Backs up from `end` to a line break, or else a space, and cuts there. Never backs up past
    the middle of the window."""
    floor = start + (end - start) // 2
    for sep in ("\n", " "):
        cut = text.rfind(sep, floor, end)
        if cut > start:
            return cut + 1
    return end


# ── page ────────────────────────────────────────────────────


@cache
def _encoding() -> tiktoken.Encoding:
    return tiktoken.get_encoding(ENCODING)


def count_tokens(text: str) -> int:
    # encode_ordinary counts a special-token string in the text, such as "<|endoftext|>", as
    # ordinary text.
    return len(_encoding().encode_ordinary(text))


@dataclass
class _Unit:
    text: str
    sep: str  # what joins it to the unit before it in the same chunk
    heading: bool  # a good place to cut is right before it
    head: str | None = None  # table header row to prepend when a chunk starts with this unit


@dataclass
class _Block:
    text: str
    table: bool
    heading: bool


def blocks(text: str) -> list[_Block]:
    """Blocks separated by blank lines and by heading and table boundaries. Lines are kept as
    they are."""
    out: list[_Block] = []
    cur: list[str] = []
    table = heading = False

    def flush() -> None:
        if cur:
            out.append(_Block("\n".join(cur), table, heading))
            cur.clear()

    for line in text.splitlines():
        s = line.strip()
        if not s:
            flush()
            continue
        is_table, is_heading = s.startswith("|"), s.startswith("#")
        if is_heading or (cur and is_table != table):
            flush()
        if not cur:
            table, heading = is_table, is_heading
        cur.append(line.rstrip())
    flush()
    return out


def _join(us: list[_Unit]) -> str:
    # A chunk that starts in the middle of a table gets the header row first.
    text = (f"{us[0].head}\n" if us[0].head else "") + us[0].text
    return (text + "".join(u.sep + u.text for u in us[1:])).strip()


def _split_keep(text: str, pattern: re.Pattern) -> list[str]:
    """Splits at the pattern, leaving each separator at the end of the part before it. Joined, the
    parts give back the text."""
    parts, last = [], 0
    for m in pattern.finditer(text):
        parts.append(text[last:m.end()])
        last = m.end()
    parts.append(text[last:])
    return [p for p in parts if p]


@dataclass(frozen=True)
class PageSplitter:
    max_tokens: int

    def split(self, text: str) -> list[str]:
        text = text.strip()
        if not text:
            return []
        if count_tokens(text) <= self.max_tokens:
            return [text]
        pieces = self._pack(self._units(text))
        # Packing estimates sizes, so a piece can exceed the cap now and then. Only those are cut
        # by characters.
        return [
            q for p in pieces
            for q in (self._cut(p) if count_tokens(p) > self.max_tokens else [p])
        ]

    def _units(self, text: str) -> list[_Unit]:
        """The units to pack. A block over the cap is broken up first, but packing is done once
        over the whole page. Packing block by block would leave chunks at block boundaries that
        hold only a heading, a header row or the tail of a sentence."""
        out: list[_Unit] = []
        for b in self._attach_headings(blocks(text)):
            if count_tokens(b.text) <= self.max_tokens:
                out.append(_Unit(b.text, SEP, b.heading))
            elif b.table:
                out += self._table_units(b)
            else:
                parts = self._fit(b.text)
                out += [
                    _Unit(p, SEP if i == 0 else "", b.heading and i == 0)
                    for i, p in enumerate(parts)
                ]
        return out

    def _table_units(self, b: _Block) -> list[_Unit]:
        lines = b.text.split("\n")
        head = (
            "\n".join(lines[:2]) if len(lines) > 2 and _TABLE_RULE.match(lines[1].strip()) else ""
        )
        rows = lines[2:] if head else lines
        # If a row would exceed the cap together with the header, give up repeating the header
        # and treat the table as plain lines.
        if not head or any(count_tokens(f"{head}\n{r}") > self.max_tokens for r in rows):
            parts = [p for line in lines for p in self._fit(line)]
            return [
                _Unit(p, SEP if i == 0 else "\n", b.heading and i == 0) for i, p in enumerate(parts)
            ]
        first = _Unit(f"{head}\n{rows[0]}", SEP, b.heading)
        return [first, *(_Unit(r, "\n", False, head) for r in rows[1:])]

    def _attach_headings(self, bs: list[_Block]) -> list[_Block]:
        out: list[_Block] = []
        for b in bs:
            prev = out[-1] if out else None
            if (
                prev
                and prev.heading
                and not prev.table
                and not b.table
                and count_tokens(prev.text) < HEADING_ONLY_TOKENS
            ):
                out[-1] = _Block(prev.text + SEP + b.text, False, True)
            else:
                out.append(b)
        return out

    def _pack(self, units: list[_Unit]) -> list[str]:
        """Packs the units in order. Stays under the cap and cuts close to the size that divides
        what is left evenly.

        Before a unit that starts with a heading it cuts once the chunk is half the goal. Sizes
        are estimated as the sum of the units' tokens, and the text is only encoded near the cap.
        Encoding every candidate would mean dozens of encodings per page.
        """
        sizes = [count_tokens(u.text) for u in units]
        # Tokens left from each unit on, as a running sum from the end. Summing again per unit is
        # quadratic and took tens of seconds on a text with tens of thousands of paragraphs.
        rest = list(itertools.accumulate(reversed(sizes)))[::-1]

        def target(i: int) -> float:
            return rest[i] / math.ceil(rest[i] / self.max_tokens)

        groups: list[list[_Unit]] = []
        cur: list[_Unit] = []
        cur_n = 0
        goal = target(0)
        for i, (u, n) in enumerate(zip(units, sizes, strict=True)):
            if cur:
                est = cur_n + n + 1
                over = est > self.max_tokens and (
                    est > self.max_tokens * 1.2 or count_tokens(_join([*cur, u])) > self.max_tokens
                )
                # Do not cut when everything left still fits: that would leave a chunk holding
                # only a tail, such as a page-number footer.
                fits_rest = cur_n + rest[i] + (len(units) - i) <= self.max_tokens
                # Cut here when that lands closer to the goal than adding this unit would.
                closer = abs(cur_n - goal) <= abs(cur_n + n - goal)
                if over or (not fits_rest and (closer or (u.heading and cur_n >= goal / 2))):
                    groups.append(cur)
                    cur, cur_n, goal = [], 0, target(i)
            if not cur and u.head:
                cur_n += count_tokens(u.head) + 1
            cur.append(u)
            cur_n += n + (1 if len(cur) > 1 else 0)
        if cur:
            groups.append(cur)
        self._rebalance(groups)
        return [t for g in groups if (t := _join(g))]

    def _rebalance(self, groups: list[list[_Unit]]) -> None:
        """Moves units across a boundary that left a small chunk, as when a chunk filled to the
        cap leaves a footer or a source line on its own. A unit moves only if that narrows the
        difference between the two chunks."""
        small = self.max_tokens // 8
        for i in range(len(groups) - 1):
            a, b = groups[i], groups[i + 1]
            na, nb = count_tokens(_join(a)), count_tokens(_join(b))
            while min(na, nb) < small:
                if na > nb and len(a) > 1:
                    a2, b2 = a[:-1], [a[-1], *b]
                elif nb > na and len(b) > 1:
                    a2, b2 = [*a, b[0]], b[1:]
                else:
                    break
                na2, nb2 = count_tokens(_join(a2)), count_tokens(_join(b2))
                if max(na2, nb2) > self.max_tokens or abs(na2 - nb2) >= abs(na - nb):
                    break
                a, b, na, nb = a2, b2, na2, nb2
            groups[i], groups[i + 1] = a, b

    def _fit(self, text: str) -> list[str]:
        """Breaks a paragraph over the cap by sentences, then lines, then characters. Joined, the
        parts give back the text."""
        if count_tokens(text) <= self.max_tokens:
            return [text]
        splitters: list[Callable[[str], list[str]]] = [
            lambda s: _split_keep(s, _SENT_END),
            lambda s: s.splitlines(keepends=True),
        ]
        for split in splitters:
            parts = split(text)
            if len(parts) > 1:
                return [u for p in parts for u in self._fit(p)]
        return self._cut(text)

    def _cut(self, text: str) -> list[str]:
        """Cuts by characters: the longest prefix under the cap, ending at a space when there is
        one near the end."""
        out = []
        text = text.strip()
        while text:
            if count_tokens(text) <= self.max_tokens:
                out.append(text)
                break
            lo, hi = 1, len(text)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if count_tokens(text[:mid]) <= self.max_tokens:
                    lo = mid
                else:
                    hi = mid - 1
            space = text.rfind(" ", 0, lo)
            end = space if space > lo * 0.8 else lo
            out.append(text[:end].strip())
            text = text[end:].strip()
        return [p for p in out if p]
