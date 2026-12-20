"""read-pptx.python-pptx: a slide is a page, order by position, lists, tables, charts, groups,
notes, hidden slides, wrapped shapes, SmartArt, EMF text, the view flag of complex pages, and files
that cannot be opened."""

import struct
import zipfile
from pathlib import Path

import pytest
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.opc.package import Part
from pptx.opc.packuri import PackURI
from pptx.oxml import parse_xml
from pptx.util import Inches
from processor_baseline import ooxml
from processor_baseline.read_pptx import ReadPptx, deck
from processor_baseline.read_pptx.charts import format_value
from processor_baseline.read_pptx.metafile import emf_text

from sergo_processor.processor import Context, Reject, SplitOptions

NS = ('xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
      'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
      'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"')


def _sp(text: str, x: int, y: int, ph: str = "", shape_id: int = 90) -> str:
    """Returns the XML of a text box. With ph it is a placeholder of that type."""
    nv = f'<p:nvPr><p:ph type="{ph}"/></p:nvPr>' if ph else "<p:nvPr/>"
    return (f'<p:sp {NS}><p:nvSpPr><p:cNvPr id="{shape_id}" name="s{shape_id}"/><p:cNvSpPr/>{nv}'
            f'</p:nvSpPr><p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="100" cy="100"/>'
            f'</a:xfrm></p:spPr><p:txBody><a:bodyPr/><a:p><a:r><a:t>{text}</a:t></a:r></a:p>'
            f'</p:txBody></p:sp>')


def _tree(slide):
    return slide.shapes._spTree


def _deck(path: Path) -> None:
    prs = Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[0])
    s1.shapes.title.text = "Quarterly report"
    s1.placeholders[1].text = "Prepared by Ops"
    s2 = prs.slides.add_slide(prs.slide_layouts[1])
    # Ahead of the title in the shape tree but low on the slide: it has to come after the title and
    # the list
    _tree(s2).insert(2, parse_xml(_sp("Source: survey", 0, Inches(6.5))))
    s2.shapes.title.text = "Numbers"
    body = s2.placeholders[1].text_frame
    body.text = "First"
    para = body.add_paragraph()
    para.text, para.level = "Detail", 1
    s2.notes_slide.notes_text_frame.text = "Say this out loud"
    s3 = prs.slides.add_slide(prs.slide_layouts[5])
    s3.shapes.title.text = "Table and chart"
    table = s3.shapes.add_table(3, 3, Inches(0.5), Inches(1.5), Inches(4), Inches(1.5)).table
    for r, row in enumerate([("Region", "Q1", "Q2"), ("North", "1|2", "3"), ("South", "", "")]):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    table.cell(2, 1).merge(table.cell(2, 2))
    table.cell(2, 1).text = "merged"
    data = CategoryChartData()
    data.categories = ["Q1", "Q2"]
    data.add_series("Revenue", (1.5, 2.5))
    data.add_series("Cost", (1, 2))
    s3.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(5), Inches(1.5), Inches(4),
                        Inches(3), data)
    s4 = prs.slides.add_slide(prs.slide_layouts[6])
    group = s4.shapes.add_group_shape()
    group.shapes.add_textbox(Inches(1), Inches(1), Inches(3), Inches(1)).text = "Inside a group"
    prs.slides.add_slide(prs.slide_layouts[6])  # an empty slide
    s6 = prs.slides.add_slide(prs.slide_layouts[5])
    s6.shapes.title.text = "Backup"
    s6._element.set("show", "0")
    prs.save(path)


async def test_a_slide_is_a_page_in_reading_order(tmp_path):
    path = tmp_path / "deck.pptx"
    _deck(path)
    out = await ReadPptx().run(Context.for_file(path, SplitOptions()))
    by_page = {c.page: c for c in out.chunks}
    # The empty slide keeps its place as an empty piece
    assert sorted(by_page) == [1, 2, 3, 4, 5, 6]
    assert by_page[1].text == "# Quarterly report\n\nPrepared by Ops"
    assert by_page[1].metadata["heading"] == "Quarterly report"
    # The title first, the rest by position. A content placeholder is a list, and the notes come
    # last.
    assert by_page[2].text == ("# Numbers\n\n- First\n  - Detail\n\nSource: survey\n\n"
                               "Notes:\nSay this out loud")
    assert by_page[4].text == "Inside a group"
    assert by_page[5].text == "" and by_page[5].metadata["view"] is False
    assert by_page[6].metadata["hidden"] is True and by_page[6].text == "# Backup"
    assert out.warnings == []


async def test_tables_and_charts_are_markdown_tables(tmp_path):
    path = tmp_path / "deck.pptx"
    _deck(path)
    page = (await ReadPptx().run(Context.for_file(path, SplitOptions()))).chunks[2]
    assert page.page == 3
    # A horizontal merge keeps the value in the first column only, and '|' is escaped
    assert ("| Region | Q1 | Q2 |\n| --- | --- | --- |\n| North | 1\\|2 | 3 |\n"
            "| South | merged |  |") in page.text
    assert ("Chart\n| | Revenue | Cost |\n| --- | --- | --- |\n| Q1 | 1.5 | 1 |\n| Q2 | 2.5 | 2 |"
            in page.text)
    assert page.metadata["charts"] == 1 and page.metadata["view"] is True  # always, with a chart


def test_chart_numbers_follow_the_chart_format():
    assert format_value("41275", "mmm-yy") == "2013-01"  # dates are stored as Excel serial numbers
    assert format_value("41275", "yyyy-mm-dd") == "2013-01-01"
    assert format_value("81.511727388151812", "0.0") == "81.5"
    assert format_value("0.4567", "0%") == "46%"
    assert format_value("1234567.891", "#,##0") == "1,234,568"
    assert format_value("3.14159265", "General") == "3.14159"
    assert format_value("n/a", "0.0") == "n/a"


def _with_slide_xml(path: Path, edit) -> None:
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "Title"
    edit(prs, slide)
    prs.save(path)


async def test_alternate_content_reads_the_choice_not_the_fallback(tmp_path):
    def edit(prs, slide):
        alt = (f'<mc:AlternateContent {NS}><mc:Choice Requires="a14">{_sp("Equation box", 0, 900)}'
               f'</mc:Choice><mc:Fallback>{_sp("Old picture text", 0, 900, shape_id=91)}'
               f'</mc:Fallback></mc:AlternateContent>')
        _tree(slide).append(parse_xml(alt))

    path = tmp_path / "alt.pptx"
    _with_slide_xml(path, edit)
    text = (await ReadPptx().run(Context.for_file(path, SplitOptions()))).chunks[0].text
    assert "Equation box" in text and "Old picture text" not in text


async def test_slide_numbers_and_dates_drop_footers_and_layout_text_come_once(tmp_path):
    prs = Presentation()
    master = prs.slide_master
    master.shapes._spTree.append(parse_xml(_sp("Acme Corp", 0, 0, shape_id=95)))
    for n in (1, 2):
        slide = prs.slides.add_slide(prs.slide_layouts[5])
        slide.shapes.title.text = f"Slide {n}"
        tree = _tree(slide)
        tree.append(parse_xml(_sp(str(n), 0, 10, ph="sldNum", shape_id=96)))
        tree.append(parse_xml(_sp("June 2026", 0, 10, ph="dt", shape_id=97)))
        tree.append(parse_xml(_sp("Board meeting", 0, 10, ph="ftr", shape_id=98)))
    path = tmp_path / "margins.pptx"
    prs.save(path)
    chunks = (await ReadPptx().run(Context.for_file(path, SplitOptions()))).chunks
    assert chunks[0].text == "# Slide 1\n\nBoard meeting\nAcme Corp"
    assert chunks[1].text == "# Slide 2"


async def test_smartart_text_is_a_nested_list(tmp_path):
    data = (
        '<dgm:dataModel xmlns:dgm="http://schemas.openxmlformats.org/drawingml/2006/diagram" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><dgm:ptLst>'
        '<dgm:pt modelId="0" type="doc"/>'
        + "".join(f'<dgm:pt modelId="{i}"><dgm:t><a:p><a:r><a:t>{t}</a:t></a:r></a:p></dgm:t>'
                  f'</dgm:pt>' for i, t in ((1, "Plan"), (2, "Detail"), (3, "Do")))
        + '<dgm:pt modelId="9" type="parTrans"/></dgm:ptLst><dgm:cxnLst>'
        '<dgm:cxn modelId="c1" srcId="0" destId="1" srcOrd="0"/>'
        '<dgm:cxn modelId="c2" srcId="1" destId="2" srcOrd="0"/>'
        '<dgm:cxn modelId="c3" srcId="0" destId="3" srcOrd="1"/>'
        '</dgm:cxnLst></dgm:dataModel>')

    def edit(prs, slide):
        part = Part(PackURI("/ppt/diagrams/data1.xml"),
                    "application/vnd.openxmlformats-officedocument.drawingml.diagramData+xml",
                    prs.part.package, data.encode())
        rid = slide.part.relate_to(part, RT.DIAGRAM_DATA)
        frame = (f'<p:graphicFrame {NS}><p:nvGraphicFramePr><p:cNvPr id="50" name="d"/>'
                 '<p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr><p:xfrm>'
                 '<a:off x="0" y="900"/><a:ext cx="100" cy="100"/></p:xfrm><a:graphic>'
                 '<a:graphicData '
                 'uri="http://schemas.openxmlformats.org/drawingml/2006/diagram"><dgm:relIds '
                 'xmlns:dgm="http://schemas.openxmlformats.org/drawingml/2006/diagram" '
                 f'r:dm="{rid}"/></a:graphicData></a:graphic></p:graphicFrame>')
        _tree(slide).append(parse_xml(frame))

    path = tmp_path / "smart.pptx"
    _with_slide_xml(path, edit)
    page = (await ReadPptx().run(Context.for_file(path, SplitOptions()))).chunks[0]
    assert page.text == "# Title\n\n- Plan\n  - Detail\n- Do"
    # SmartArt with little text
    assert page.metadata["smartart"] == 1 and page.metadata["view"] is True


def _emf(*records: tuple[int, int, str]) -> bytes:
    """Builds a minimal EMF that holds only EMR_EXTTEXTOUTW records, one per (x, y, text)."""
    out = b""
    for x, y, text in records:
        raw = text.encode("utf-16-le")
        body = struct.pack("<4i", 0, 0, 0, 0) + struct.pack("<Iff", 1, 1.0, 1.0)
        body += struct.pack("<iiIII", x, y, len(text), 76, 0) + struct.pack("<4i", 0, 0, 0, 0)
        body += struct.pack("<I", 0)
        size = 8 + len(body) + len(raw)
        size += (-size) % 4
        out += struct.pack("<II", 84, size) + body + raw + b"\0" * ((-len(raw)) % 4)
    return out + struct.pack("<II", 14, 20) + b"\0" * 12


def test_emf_text_joins_letters_drawn_one_by_one():
    # A picture that writes every letter as its own record: a space is added only where the gap is
    # wider than the letter width (10). A different y is another line.
    letters = [(i * 10 + (20 if i >= 3 else 0), 0, ch) for i, ch in enumerate("TopNet")]
    assert emf_text(_emf(*letters, (0, 500, "Total"), (60, 500, "42"))) == "Top Net\nTotal 42"


async def test_empty_deck_is_no_text_not_a_failure(tmp_path):
    prs = Presentation()
    prs.slides.add_slide(prs.slide_layouts[6])
    path = tmp_path / "empty.pptx"
    prs.save(path)
    out = await ReadPptx().run(Context.for_file(path, SplitOptions()))
    assert out.chunks == [] and "No text in the slides" in out.warnings[0]


def _rewrite(src: Path, dst: Path, edit) -> None:
    with zipfile.ZipFile(src) as z, zipfile.ZipFile(dst, "w") as out:
        for info in z.infolist():
            data = edit(info.filename, z.read(info.filename))
            if data is not None:
                out.writestr(info.filename, data)


async def test_slideshows_and_missing_slide_parts_still_read(tmp_path):
    base = tmp_path / "deck.pptx"
    _deck(base)
    show = tmp_path / "show.pptx"
    _rewrite(base, show, lambda n, d: d.replace(b"presentation.main+xml", b"slideshow.main+xml")
             if n == "[Content_Types].xml" else d)
    assert len((await ReadPptx().run(Context.for_file(show, SplitOptions()))).chunks) == 6
    gone = tmp_path / "gone.pptx"
    _rewrite(base, gone, lambda n, d: None if n == "ppt/slides/slide3.xml" else d)
    chunks = (await ReadPptx().run(Context.for_file(gone, SplitOptions()))).chunks
    assert [c.page for c in chunks] == [1, 2, 3, 4, 5, 6] and chunks[2].text == ""


@pytest.mark.parametrize("make, message", [
    (lambda p, base: p.write_bytes(b""), "The file is empty"),
    (lambda p, base: p.write_bytes(ooxml.OLE_MAGIC + b"\0" * 100), "password-protected"),
    (lambda p, base: p.write_bytes(b"not a zip at all"), "isn't a PowerPoint file"),
    (lambda p, base: _rewrite(base, p, lambda n, d: d.replace(
        b"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument",
        b"http://purl.oclc.org/ooxml/officeDocument/relationships/officeDocument")
        if n == "_rels/.rels" else d), "Strict Open XML"),
    (lambda p, base: _rewrite(base, p, lambda n, d: None if n == "ppt/presentation.xml" else d),
     "missing parts"),
    # The Office theme (.thmx) of a document saved as a web page: the package's main part is a theme
    (lambda p, base: _rewrite(base, p, lambda n, d: d.replace(b"ppt/presentation.xml",
                                                              b"ppt/theme/theme1.xml")
                              if n == "_rels/.rels" else d), "isn't a PowerPoint presentation"),
])
async def test_files_that_cant_be_opened_are_a_reject(tmp_path, make, message):
    base = tmp_path / "base.pptx"
    _deck(base)
    path = tmp_path / "bad.pptx"
    make(path, base)
    with pytest.raises(Reject, match=message):
        await ReadPptx().run(Context.for_file(path, SplitOptions()))


async def test_library_errors_while_reading_are_a_reject(tmp_path, monkeypatch):
    # An exception raised inside python-pptx (it looks up a relationship that does not exist) is the
    # same every time for the same file, so it is a Reject. The last frame tells where it came from.
    monkeypatch.setattr("pptx.slide.Slide.has_notes_slide",
                        property(lambda slide: slide.part.part_related_by("urn:missing")))
    path = tmp_path / "deck.pptx"
    _deck(path)
    with pytest.raises(Reject, match="Can't read this PowerPoint file's contents") as caught:
        await ReadPptx().run(Context.for_file(path, SplitOptions()))
    assert caught.value.detail.startswith("KeyError")


async def test_our_own_bug_while_reading_is_not_a_reject(tmp_path, monkeypatch):
    def broken(slide):
        raise RuntimeError("bug in read_pptx")

    monkeypatch.setattr(deck, "speaker_notes", broken)
    path = tmp_path / "deck.pptx"
    _deck(path)
    with pytest.raises(RuntimeError, match="bug in read_pptx"):
        await ReadPptx().run(Context.for_file(path, SplitOptions()))


def test_announces_pptx():
    a = ReadPptx().announcement()
    assert a.id == "read-pptx.python-pptx" and a.input_formats == ["pptx"] and not a.uses_model

