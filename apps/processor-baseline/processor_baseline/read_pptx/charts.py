"""The data of a chart as text: a "Chart: title" line and a Markdown table with one row per category
and one column per series. Values are read from the caches the chart part keeps of its worksheet and
are written in the chart's own number format."""

import datetime
import re
from typing import NamedTuple

from processor_baseline.ooxml import escape_cell
from processor_baseline.read_pptx.markup import tag
from processor_baseline.read_pptx.text import plain_text

# A time-series chart can run to tens of thousands of characters on one slide. Rows beyond this are
# only counted.
MAX_CHART_ROWS = 120
_DATE_CODE = re.compile(r"(?i)^(?:[^\"]|\"[^\"]*\")*[ymd]")
_LAST_EXCEL_DAY = 2_958_466  # the serial number after 9999-12-31


class _Series(NamedTuple):
    name: str
    categories: list[str]
    values: list[str]


def chart_text(root) -> str:
    """Reads a chart part (bar, line, pie, scatter, ...)."""
    chart = root.find(tag("c:chart"))
    if chart is None:
        return ""
    series: list[_Series] = []
    for ser in chart.iter(tag("c:ser")):
        tx = ser.find(tag("c:tx"))
        name = (_cached_values(tx) or [plain_text(tx)])[0] if tx is not None else ""
        name = name or f"Series {len(series) + 1}"
        cats = _cached_values(ser.find(tag("c:cat"))) or _cached_values(ser.find(tag("c:xVal")))
        vals = _cached_values(ser.find(tag("c:val"))) or _cached_values(ser.find(tag("c:yVal")))
        series.append(_Series(name, cats, vals))
    axes = [plain_text(ax.find(tag("c:title")))
            for ax in chart.iter(tag("c:catAx"), tag("c:valAx"), tag("c:dateAx"))]
    return _chart_table(plain_text(chart.find(tag("c:title"))), series, [a for a in axes if a])


def chartex_text(root) -> str:
    """Reads a chartex chart part (waterfall, treemap, box plot, ...). Its data is in the cx:data
    elements of cx:chartData."""
    data: list[tuple[list[str], list[str]]] = []  # (categories, values) of each series
    for el in root.iter(tag("cx:data")):
        cats, vals = [], []
        for dim in el:
            pts = [pt.text or "" for pt in dim.iter(tag("cx:pt"))]
            if dim.tag == tag("cx:strDim"):
                cats = pts
            elif dim.tag == tag("cx:numDim"):
                vals = [format_value(v, "") for v in pts]
        data.append((cats, vals))
    names = [plain_text(s.find(tag("cx:tx"))) for s in root.iter(tag("cx:series"))]
    series = [_Series((names[i] if i < len(names) else "") or f"Series {i + 1}", cats, vals)
              for i, (cats, vals) in enumerate(data)]
    return _chart_table(plain_text(root.find(f".//{tag('cx:title')}")), series, [])


def _cached_values(el) -> list[str]:
    """Returns the values of the first cache under an element (c:strCache, c:numCache, ...) in idx
    order. Numbers are formatted with the cache's formatCode."""
    if el is None:
        return []
    found: dict[int, str] = {}
    for cache in el.iter(tag("c:strCache"), tag("c:numCache"), tag("c:multiLvlStrCache"),
                         tag("c:strLit"), tag("c:numLit")):
        code_el = cache.find(tag("c:formatCode"))
        code = code_el.text or "" if code_el is not None else ""
        numeric = cache.tag in (tag("c:numCache"), tag("c:numLit"))
        for pt in cache.iter(tag("c:pt")):
            v = pt.find(tag("c:v"))
            if v is not None and v.text is not None:
                text = format_value(v.text, pt.get("formatCode") or code) if numeric else v.text
                found.setdefault(int(pt.get("idx", len(found))), text)
        if found:
            break
    return [found[k] for k in sorted(found)]


def format_value(raw: str, code: str) -> str:
    """Formats a number close to how the chart shows it. A date format gives a date (the value is
    stored as an Excel serial number). Decimals, percent and thousands separators follow the format.
    Without a format (General), six significant digits."""
    try:
        value = float(raw)
    except ValueError:
        return raw
    code = code.split(";")[0]
    is_date = code and _DATE_CODE.match(code.replace("[", "").replace("]", ""))
    if is_date and 0 < value < _LAST_EXCEL_DAY:
        day = datetime.date(1899, 12, 30) + datetime.timedelta(days=int(value))
        return day.isoformat() if "d" in code.lower() else day.strftime("%Y-%m")
    percent = "%" in code
    if percent:
        value *= 100
    decimals = re.search(r"\.([0#]+)", code)
    comma = "," if "," in code else ""
    if decimals:
        text = f"{value:{comma}.{len(decimals.group(1))}f}"
    elif code and code.lower() != "general" and re.search(r"[0#]", code):
        text = f"{value:{comma}.0f}"
    else:
        text = f"{value:.6g}"
    return text + ("%" if percent else "")


def _chart_table(title: str, series: list[_Series], axes: list[str]) -> str:
    """Builds a table under a "Chart: title (axis / axis)" line: rows are categories, columns are
    series."""
    head = "Chart" + (f": {title}" if title else "") + (f" ({' / '.join(axes)})" if axes else "")
    if not series:
        return head if title else ""
    cats = max((s.categories for s in series), key=len)
    rows = max(len(cats), *(len(s.values) for s in series))
    if rows == 0:
        return head + "\n" + ", ".join(s.name for s in series)
    lines = [head, "| | " + " | ".join(escape_cell(s.name) for s in series) + " |",
             "|" + " --- |" * (len(series) + 1)]
    for i in range(min(rows, MAX_CHART_ROWS)):
        cat = escape_cell(cats[i] if i < len(cats) else str(i + 1))
        values = (s.values[i] if i < len(s.values) else "" for s in series)
        lines.append(f"| {cat} | " + " | ".join(values) + " |")
    if rows > MAX_CHART_ROWS:
        lines.append(f"({rows - MAX_CHART_ROWS} more rows)")
    return "\n".join(lines)
