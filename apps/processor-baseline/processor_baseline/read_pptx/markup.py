"""The PresentationML and DrawingML names the pptx reader looks for."""

from lxml import etree

NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "mc": "http://schemas.openxmlformats.org/markup-compatibility/2006",
    "c": "http://schemas.openxmlformats.org/drawingml/2006/chart",
    "cx": "http://schemas.microsoft.com/office/drawing/2014/chartex",
    "dgm": "http://schemas.openxmlformats.org/drawingml/2006/diagram",
}

# What a graphic frame holds (the uri of its a:graphicData)
GRAPHIC_TABLE = "http://schemas.openxmlformats.org/drawingml/2006/table"
GRAPHIC_CHART = "http://schemas.openxmlformats.org/drawingml/2006/chart"
GRAPHIC_CHARTEX = "http://schemas.microsoft.com/office/drawing/2014/chartex"
GRAPHIC_DIAGRAM = "http://schemas.openxmlformats.org/drawingml/2006/diagram"
GRAPHIC_OLE = "http://schemas.openxmlformats.org/presentationml/2006/ole"

# Placeholder types
TITLES = {"title", "ctrTitle"}
DROPPED = {"sldNum", "dt", "hdr"}  # slide number, date: differ per page, nothing to search for
FOOTER = "ftr"

_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)


def tag(name: str) -> str:
    """Returns the name lxml uses for a prefixed tag or attribute: tag("a:t") is
    "{http://schemas.openxmlformats.org/drawingml/2006/main}t"."""
    prefix, local = name.split(":")
    return f"{{{NS[prefix]}}}{local}"


def parse(blob: bytes):
    """Parses the XML of a part python-pptx keeps as bytes (a chart, the data of a SmartArt)."""
    return etree.fromstring(blob, _PARSER)


def placeholder(shape):
    """Returns the p:ph element of a shape, or None when the shape is not a placeholder."""
    for path in ("p:nvSpPr", "p:nvPicPr", "p:nvGraphicFramePr", "p:nvCxnSpPr"):
        nv = shape.find(f"{tag(path)}/{tag('p:nvPr')}")
        if nv is not None:
            return nv.find(tag("p:ph"))
    return None
