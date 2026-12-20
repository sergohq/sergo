"""Paragraph styles of a docx: what the reader needs from styles.xml (name, outline level, list),
and which paragraphs are headings or table-of-contents lines."""

import re
from dataclasses import dataclass

from docx.oxml.ns import qn
from docx.styles import BabelFish

from processor_baseline.read_docx.markup import NUM_PR, OUTLINE_LEVEL, P_STYLE, VAL, as_int, num_pr

_TOC_STYLE = re.compile(r"(?i)^(toc|contents) ?\d$")  # Word: "toc 1", LibreOffice: "Contents 1"


@dataclass
class StyleFacts:
    name: str
    outline: int | None  # the style's own outlineLvl
    num: tuple[str | None, str | None] | None  # (numId, ilvl) inherited along basedOn

    @property
    def is_toc(self) -> bool:
        return bool(_TOC_STYLE.match(self.name))

    @property
    def is_list(self) -> bool:
        """Whether this is one of the built-in list styles (List Bullet, List Paragraph, ...)."""
        return self.name.startswith("List")


@dataclass
class _OwnProperties:
    """What one style writes itself, before inheritance."""

    name: str
    based_on: str | None
    outline: int | None
    num: tuple[str | None, str | None] | None


class Styles:
    """Paragraph style id → name, outline level and list. python-docx's p.style searches styles.xml
    again on every call (all of it for a paragraph without a style, to find the default), which took
    about 70% of the time on large documents. This table is built once per document."""

    def __init__(self, root):
        self.default: str | None = None
        own = self._read(root)
        self.facts: dict[str, StyleFacts] = {
            sid: StyleFacts(style.name, style.outline, _inherited_list(own, sid))
            for sid, style in own.items()}

    def _read(self, root) -> dict[str, _OwnProperties]:
        """Returns the paragraph styles by id, and notes which one is the default."""
        own: dict[str, _OwnProperties] = {}
        for s in root.iter(qn("w:style")):
            if s.get(qn("w:type")) != "paragraph":
                continue
            sid = s.get(qn("w:styleId"))
            name, based = s.find(qn("w:name")), s.find(qn("w:basedOn"))
            outline, num = s.find(OUTLINE_LEVEL), s.find(NUM_PR)
            shown = BabelFish.internal2ui(name.get(VAL) or "") if name is not None else sid
            own[sid] = _OwnProperties(
                name=shown or "",
                based_on=based.get(VAL) if based is not None else None,
                outline=as_int(outline.get(VAL)) if outline is not None else None,
                num=num_pr(num) if num is not None else None,
            )
            if s.get(qn("w:default")) in ("1", "true", "on"):
                self.default = sid
        return own

    def of(self, p) -> tuple[str | None, StyleFacts | None]:
        """Returns the paragraph's style id and its facts."""
        el = p.find(P_STYLE)
        sid = el.get(VAL) if el is not None else None
        if sid not in self.facts:
            sid = self.default  # an undefined id becomes the default style (same as python-docx)
        return sid, self.facts.get(sid)


def _inherited_list(own: dict[str, _OwnProperties], sid: str,
                    ) -> tuple[str | None, str | None] | None:
    """Returns the (numId, ilvl) a style ends up with along its basedOn chain. The two are inherited
    separately: some styles only change the level within the parent's list."""
    num_id = ilvl = None
    seen, cur = set(), sid
    while cur in own and cur not in seen and (num_id is None or ilvl is None):
        seen.add(cur)
        if own[cur].num:
            num_id = num_id if num_id is not None else own[cur].num[0]
            ilvl = ilvl if ilvl is not None else own[cur].num[1]
        cur = own[cur].based_on
    return (num_id, ilvl) if num_id is not None or ilvl is not None else None


def heading_level(p, facts: StyleFacts | None) -> int:
    """Returns 1 to 6 for a heading and 0 otherwise. Checked in order: the style name (Title,
    Heading N), the style id written on the paragraph (HeadingN, for files without style
    definitions), then the outline level (outlineLvl of the paragraph or of its style, for styles a
    user renamed and for localized style names). The written id is read directly and not through
    Styles.of, which turns an undefined id into the default style."""
    name = facts.name if facts is not None else ""
    if name == "Title":
        return 1
    written = p.find(P_STYLE)
    style_id = (written.get(VAL) if written is not None else None) or ""
    for label in (name.removeprefix("Heading "), style_id.removeprefix("Heading")):
        if label.isdigit():
            return min(int(label), 6)
    own = p.find(OUTLINE_LEVEL)
    for level in (as_int(own.get(VAL)) if own is not None else None,
                  facts.outline if facts is not None else None):
        if level is not None and 0 <= level < 9:  # 9 means body text
            return min(level + 1, 6)
    return 0
