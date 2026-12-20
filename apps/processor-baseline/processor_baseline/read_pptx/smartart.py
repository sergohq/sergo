"""The text of a SmartArt, read from its data part (the diagram's data model)."""

from processor_baseline.read_pptx.markup import tag
from processor_baseline.read_pptx.text import plain_text

_TEXT_POINTS = ("node", "asst")  # the point types that hold text a person wrote


def smartart_text(root) -> str:
    """Returns the text of a SmartArt as a nested '- ' list: the points (dgm:pt) of its data part,
    in the tree order of the parOf connections, indented by depth."""
    kinds, text = {}, {}
    for pt in root.iter(tag("dgm:pt")):
        mid = pt.get("modelId")
        kinds[mid] = pt.get("type", "node")
        words = plain_text(pt.find(tag("dgm:t")))
        if words:
            text[mid] = words
    children: dict[str, list[tuple[int, str]]] = {}
    for cxn in root.iter(tag("dgm:cxn")):
        if cxn.get("type", "parOf") == "parOf":
            children.setdefault(cxn.get("srcId"), []).append(
                (int(cxn.get("srcOrd", 0)), cxn.get("destId")))
    lines: list[str] = []
    seen: set[str] = set()

    def walk(mid: str, depth: int) -> None:
        for _, child in sorted(children.get(mid, [])):
            if child in seen or kinds.get(child, "node") not in _TEXT_POINTS:
                continue
            seen.add(child)
            if child in text:
                lines.append("  " * depth + "- " + text[child])
            walk(child, depth + (child in text))

    root_id = next((m for m, kind in kinds.items() if kind == "doc"), None)
    if root_id:
        walk(root_id, 0)
    lines += [f"- {words}" for mid, words in text.items()  # points the tree did not reach
              if mid not in seen and kinds.get(mid, "node") in _TEXT_POINTS]
    return "\n".join(lines)
