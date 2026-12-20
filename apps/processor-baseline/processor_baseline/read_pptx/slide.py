"""Reads the shapes of one slide: the text of each shape with its position, and the counts of
pictures, charts, SmartArt and shapes without text that decide whether the slide has to be viewed.

python-pptx's `slide.shapes` does not yield the shapes inside groups or inside mc:AlternateContent,
so the shape tree is walked as lxml elements here.
"""

from dataclasses import dataclass, field

from processor_baseline.read_pptx.charts import chart_text, chartex_text
from processor_baseline.read_pptx.markup import (
    DROPPED,
    FOOTER,
    GRAPHIC_CHART,
    GRAPHIC_CHARTEX,
    GRAPHIC_DIAGRAM,
    GRAPHIC_OLE,
    GRAPHIC_TABLE,
    TITLES,
    parse,
    placeholder,
    tag,
)
from processor_baseline.read_pptx.metafile import emf_text, wmf_text
from processor_baseline.read_pptx.smartart import smartart_text
from processor_baseline.read_pptx.text import paragraph_lines, plain_text, table_text

Box = tuple[int, int, int, int]  # left, top, width, height


@dataclass
class Block:
    """Text that came from one shape. Its position decides the order."""

    text: str
    top: int = 0
    left: int = 0
    title: bool = False


@dataclass
class SlideContent:
    """What was found on one slide."""

    blocks: list[Block] = field(default_factory=list)
    pictures: list[float] = field(default_factory=list)  # share of the slide each picture covers
    background: bool = False  # slide background picture: mostly decoration, so not part of figure
    drawings: int = 0  # shapes without text and connectors: a diagram drawn with shapes
    charts: int = 0
    smartart: int = 0
    footers: list[str] = field(default_factory=list)


@dataclass
class _Transform:
    """Maps the coordinates of shapes inside a group: from the group's chOff and chExt to its off
    and ext."""

    ox: float = 0
    oy: float = 0
    sx: float = 1
    sy: float = 1

    def inner(self, group) -> "_Transform":
        """Returns the transform for the shapes inside `group`, itself placed by this one."""
        xfrm = group.find(f"{tag('p:grpSpPr')}/{tag('a:xfrm')}")
        if xfrm is None:
            return self
        off, ext = xfrm.find(tag("a:off")), xfrm.find(tag("a:ext"))
        ch_off, ch_ext = xfrm.find(tag("a:chOff")), xfrm.find(tag("a:chExt"))
        if any(el is None for el in (off, ext, ch_off, ch_ext)):
            return self
        sx = int(ext.get("cx", 0)) / max(1, int(ch_ext.get("cx", 1)))
        sy = int(ext.get("cy", 0)) / max(1, int(ch_ext.get("cy", 1)))
        gx, gy = self.apply(int(off.get("x", 0)), int(off.get("y", 0)), 0, 0)[:2]
        return _Transform(gx - int(ch_off.get("x", 0)) * sx * self.sx,
                          gy - int(ch_off.get("y", 0)) * sy * self.sy, sx * self.sx, sy * self.sy)

    def apply(self, x: int, y: int, w: int, h: int) -> Box:
        return (int(self.ox + x * self.sx), int(self.oy + y * self.sy), int(w * self.sx),
                int(h * self.sy))


class SlideReader:
    """Walks the shape tree of one slide and collects what it finds in `content`."""

    def __init__(self, slide, width: int, height: int):
        self.slide = slide
        self.part = slide.part
        self.area = max(1, width * height)
        self.content = SlideContent()
        self.layout_boxes = _layout_boxes(slide)

    def read(self) -> SlideContent:
        c_sld = self.slide._element.find(tag("p:cSld"))
        if c_sld is None:
            return self.content
        bg = c_sld.find(tag("p:bg"))
        if bg is not None and bg.find(f".//{tag('a:blip')}") is not None:
            self.content.background = True
        tree = c_sld.find(tag("p:spTree"))
        if tree is not None:
            self._shapes(tree, _Transform())
        return self.content

    def _shapes(self, parent, transform: _Transform) -> None:
        for el in parent:
            if el.tag == tag("mc:AlternateContent"):
                # mc:Choice holds the new form (a text box with an equation, a newer shape).
                # mc:Fallback is a picture of the same thing for older apps.
                choice = el.find(tag("mc:Choice"))
                if choice is not None:
                    self._shapes(choice, transform)
            elif el.tag == tag("p:grpSp"):
                self._shapes(el, transform.inner(el))
            elif el.tag in (tag("p:sp"), tag("p:cxnSp")):
                self._text_shape(el, transform)
            elif el.tag == tag("p:pic"):
                self._picture(el, transform)
            elif el.tag == tag("p:graphicFrame"):
                self._graphic_frame(el, transform)

    def _box(self, el, transform: _Transform, xfrm=None) -> Box:
        """Returns where a shape is on the slide. A placeholder without a position of its own takes
        it from the layout, then the master."""
        if xfrm is None:
            xfrm = el.find(f"{tag('p:spPr')}/{tag('a:xfrm')}")
        off = xfrm.find(tag("a:off")) if xfrm is not None else None
        if off is not None:
            ext = xfrm.find(tag("a:ext"))
            w = int(ext.get("cx", 0)) if ext is not None else 0
            h = int(ext.get("cy", 0)) if ext is not None else 0
            return transform.apply(int(off.get("x", 0)), int(off.get("y", 0)), w, h)
        ph = placeholder(el)
        if ph is not None:
            inherited = (self.layout_boxes.get(("idx", ph.get("idx")))
                         or self.layout_boxes.get(("type", ph.get("type", "body"))))
            if inherited:
                return inherited
        return 0, 0, 0, 0

    def _share_of_slide(self, width: int, height: int) -> float:
        return width * height / self.area

    def _text_shape(self, el, transform: _Transform) -> None:
        """Reads a shape or connector: a title, a list, a text box, a footer, or a drawing without
        text."""
        ph = placeholder(el)
        kind = ph.get("type", "body") if ph is not None else None
        body = el.find(tag("p:txBody"))
        if kind in DROPPED:
            return
        if kind == FOOTER:
            if body is not None:
                self.content.footers.append(" ".join(paragraph_lines(body, bulleted=False)))
            return
        if el.find(f"{tag('p:spPr')}/{tag('a:blipFill')}") is not None:  # filled with a picture
            _, _, w, h = self._box(el, transform)
            self.content.pictures.append(self._share_of_slide(w, h))
        if not plain_text(body):
            if ph is None:
                self.content.drawings += 1
            return
        title = kind in TITLES
        # The paragraphs of a content placeholder (no type, body, obj) are a bullet list. Text boxes
        # and subtitles stay as they are.
        bulleted = ph is not None and kind in ("body", "obj") and ph.get("idx") is not None
        lines = paragraph_lines(body, bulleted=bulleted)
        if not lines:
            return
        x, y, _, _ = self._box(el, transform)
        text = "# " + " ".join(line.strip() for line in lines) if title else "\n".join(lines)
        self.content.blocks.append(Block(text, y, x, title=title))

    def _picture(self, el, transform: _Transform) -> None:
        x, y, w, h = self._box(el, transform)
        self.content.pictures.append(self._share_of_slide(w, h))
        self._metafile_text(el, x, y)

    def _graphic_frame(self, el, transform: _Transform) -> None:
        """Reads a table, chart, SmartArt or embedded object."""
        data = el.find(f"{tag('a:graphic')}/{tag('a:graphicData')}")
        if data is None:
            return
        uri = data.get("uri")
        x, y, w, h = self._box(el, transform, el.find(tag("p:xfrm")))
        text = ""
        if uri == GRAPHIC_TABLE:
            table = data.find(tag("a:tbl"))
            text = table_text(table) if table is not None else ""
        elif uri in (GRAPHIC_CHART, GRAPHIC_CHARTEX):
            self.content.charts += 1
            text = self._chart(data, uri)
        elif uri == GRAPHIC_DIAGRAM:
            self.content.smartart += 1
            ids = data.find(tag("dgm:relIds"))
            root = self._related_xml(ids.get(tag("r:dm")) if ids is not None else None)
            text = smartart_text(root) if root is not None else ""
        elif uri == GRAPHIC_OLE:
            # An embedded object, drawn as its preview picture
            self.content.pictures.append(self._share_of_slide(w, h))
            self._metafile_text(data, x, y)
        if text:
            self.content.blocks.append(Block(text, y, x))

    def _chart(self, data, uri: str) -> str:
        ref = data.find(tag("c:chart") if uri == GRAPHIC_CHART else tag("cx:chart"))
        root = self._related_xml(ref.get(tag("r:id")) if ref is not None else None)
        if root is None:
            return ""
        return chart_text(root) if uri == GRAPHIC_CHART else chartex_text(root)

    def _related_xml(self, rid: str | None):
        """Returns the parsed part a relationship id points to, or None when there is none."""
        if not rid:
            return None
        try:
            part = self.part.related_part(rid)
        except KeyError:
            return None
        return parse(part.blob) if part.blob else None

    def _metafile_text(self, el, x: int, y: int) -> None:
        """Adds the text in an EMF or WMF picture. An Excel table pasted as a picture and the
        preview of an OLE object carry their text as records."""
        for blip in el.iter(tag("a:blip")):
            rid = blip.get(tag("r:embed"))
            try:
                part = self.part.related_part(rid) if rid else None
            except KeyError:
                part = None
            name = str(part.partname).lower() if part is not None else ""
            text = (emf_text(part.blob) if name.endswith(".emf")
                    else wmf_text(part.blob) if name.endswith(".wmf") else "")
            if text.strip():
                self.content.blocks.append(Block(text, y, x))
                return


def _layout_boxes(slide) -> dict[tuple[str, str], Box]:
    """Returns where the placeholders of the slide's layout and master are, keyed by ("idx", idx)
    and by ("type", type). A placeholder inherits its position from the layout, then the master."""
    out: dict = {}
    try:
        layout = slide.slide_layout
    except Exception:  # noqa: BLE001  # no layout relationship (a minimal file made by a tool)
        return out
    try:
        sources = (layout.slide_master, layout)
    except KeyError:  # the layout has no master relationship
        sources = (layout,)
    for source in sources:
        for shape in source.placeholders:
            try:
                box = (int(shape.left or 0), int(shape.top or 0), int(shape.width or 0),
                       int(shape.height or 0))
            except Exception:  # noqa: BLE001, S112  # skip it if its position can't be read
                continue
            ph = shape._element.find(f".//{tag('p:ph')}")
            out[("idx", str(shape.placeholder_format.idx))] = box
            out[("type", ph.get("type", "body") if ph is not None else "body")] = box
    return out
