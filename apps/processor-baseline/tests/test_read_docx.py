"""read-docx.python-docx: document order, sections divided at headings, list numbers, tables,
wrapper elements, footnotes, and files that cannot be opened."""

import re
import zipfile
from pathlib import Path

import docx
import pytest
from docx.enum.section import WD_HEADER_FOOTER
from docx.enum.style import WD_STYLE_TYPE
from docx.opc.constants import CONTENT_TYPE as CT
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.oxml.parser import parse_xml
from processor_baseline import read_docx
from processor_baseline.read_docx import ReadDocx
from processor_baseline.read_docx.numbering import format_number

from sergo_processor.processor import Context, Reject, SplitOptions

EST = {"page_estimated": True}  # a docx has no pages, so chunk pages are estimates


def _report(path: Path) -> None:
    d = docx.Document()
    d.add_heading("Report", 0)
    d.add_paragraph("Intro paragraph.")
    d.add_heading("Numbers", 1)
    d.add_paragraph("first item", style="List Bullet")
    t = d.add_table(rows=3, cols=3)
    for c, v in zip(t.rows[0].cells, ("Name", "Q1", "Q2"), strict=True):
        c.text = v
    t.cell(1, 0).text, t.cell(1, 1).text = "Alpha", "1|2"
    t.cell(2, 0).merge(t.cell(2, 1)).text = "merged"
    t.cell(2, 2).text = "x"
    d.add_paragraph("After the table.")
    d.save(path)


async def test_reads_in_order_and_splits_at_headings(tmp_path):
    path = tmp_path / "r.docx"
    _report(path)
    out = await ReadDocx().run(Context.for_file(path, SplitOptions()))
    # One chunk per section, since the sections are short. Each carries its section heading, and the
    # page is an estimate (page 1 for a text this short).
    assert [(c.page, c.metadata) for c in out.chunks] == [
        (1, {"heading": "Report", **EST}), (1, {"heading": "Numbers", **EST})]
    assert out.chunks[0].text == "# Report\n\nIntro paragraph."
    assert out.chunks[1].text == (
        "# Numbers\n\n- first item\n\n"
        "| Name | Q1 | Q2 |\n| --- | --- | --- |\n| Alpha | 1\\|2 |  |\n| merged |  | x |\n\n"
        "After the table."
    )
    assert out.warnings == []


async def test_long_sections_are_cut_but_never_cross_a_heading(tmp_path):
    d = docx.Document()
    d.add_heading("One", 1)
    for i in range(30):
        d.add_paragraph(f"sentence {i} " * 10)
    d.add_heading("Two", 1)
    d.add_paragraph("short")
    path = tmp_path / "long.docx"
    d.save(path)
    out = await ReadDocx().run(Context.for_file(path, SplitOptions(chunk_size=500, overlap=0)))
    assert len(out.chunks) > 2
    assert out.chunks[0].text.startswith("# One")
    assert out.chunks[-1].text == "# Two\n\nshort"
    assert all("# Two" not in c.text for c in out.chunks[:-1])


async def test_headings_in_a_row_make_one_section_named_by_the_inner_one(tmp_path):
    d = docx.Document()
    d.add_paragraph("Before any heading.")
    d.add_heading("Chapter", 1)
    d.add_heading("Section", 2)
    d.add_paragraph("body")
    path = tmp_path / "h.docx"
    d.save(path)
    out = await ReadDocx().run(Context.for_file(path, SplitOptions()))
    assert [(c.text, c.metadata) for c in out.chunks] == [
        ("Before any heading.", EST),
        ("# Chapter\n\n## Section\n\nbody", {"heading": "Section", **EST}),
    ]


async def test_a_custom_style_with_an_outline_level_is_a_heading(tmp_path):
    # A style a user renamed, or a Korean style name: the name says nothing, the outline level does
    d = docx.Document()
    style = d.styles.add_style("장 제목", WD_STYLE_TYPE.PARAGRAPH)
    p_pr = style.element.get_or_add_pPr()
    level = OxmlElement("w:outlineLvl")
    level.set(qn("w:val"), "0")
    p_pr.append(level)
    d.add_paragraph("예산", style="장 제목")
    d.add_paragraph("본문")
    path = tmp_path / "ko.docx"
    d.save(path)
    out = await ReadDocx().run(Context.for_file(path, SplitOptions()))
    assert [(c.text, c.metadata) for c in out.chunks] == [
        ("# 예산\n\n본문", {"heading": "예산", **EST})]


async def test_a_heading_style_id_without_its_definition_is_a_heading(tmp_path):
    # A file without styles.xml (written by a generator, or the smallest possible docx): only the
    # written id tells. An undefined id takes its properties from the default style, but whether it
    # is a heading is read from the id.
    path = tmp_path / "bare.docx"
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", (
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" '
            'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" '
            f'ContentType="{CT.WML_DOCUMENT_MAIN}"/></Types>'))
        z.writestr("_rels/.rels", (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Id="r1" Type="{RT.OFFICE_DOCUMENT}" Target="word/document.xml"/>'
            '</Relationships>'))
        z.writestr("word/document.xml", (
            f'<w:document xmlns:w="{w}"><w:body>'
            '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Budget</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>whiskey</w:t></w:r></w:p></w:body></w:document>'))
    out = await ReadDocx().run(Context.for_file(path, SplitOptions()))
    assert [(c.text, c.metadata) for c in out.chunks] == [
        ("# Budget\n\nwhiskey", {"heading": "Budget", **EST})]


async def test_headers_and_footers_come_last_once_each(tmp_path):
    d = docx.Document()
    d.add_paragraph("Body text.")
    sec = d.sections[0]
    sec.header.paragraphs[0].text = "ACME Corp — Doc KDN-L-509"
    sec.footer.paragraphs[0].text = "Confidential"
    sec.different_first_page_header_footer = True
    sec.first_page_header.paragraphs[0].text = "Cover header"
    second = d.add_section()  # its header continues the previous section's: not counted again
    d.add_paragraph("More body.")
    assert second.header.is_linked_to_previous
    path = tmp_path / "h.docx"
    d.save(path)
    out = await ReadDocx().run(Context.for_file(path, SplitOptions()))
    assert out.chunks[-1].metadata == {"heading": "Headers and footers", **EST}
    assert out.chunks[-1].text == (
        "Header: ACME Corp — Doc KDN-L-509\n\nFooter: Confidential\n\n"
        "First-page header: Cover header")
    assert "Body text." in out.chunks[0].text


async def test_empty_is_no_text_and_broken_is_rejected(tmp_path):
    empty = tmp_path / "empty.docx"
    docx.Document().save(empty)
    out = await ReadDocx().run(Context.for_file(empty, SplitOptions()))
    assert out.chunks == [] and out.warnings[0].startswith("No text")
    broken = tmp_path / "broken.docx"
    broken.write_bytes(b"not a zip")
    with pytest.raises(Reject, match="This isn't a Word file") as caught:
        await ReadDocx().run(Context.for_file(broken, SplitOptions()))
    assert "not a zip" not in str(caught.value)
    assert caught.value.detail.startswith("PackageNotFoundError")


def _rewritten(tmp_path: Path, name: str, document_xml: bytes | None) -> Path:
    """Returns an empty docx with only word/document.xml replaced (or left out, for None). Produces
    files that fail on open."""
    plain = tmp_path / "plain.docx"
    docx.Document().save(plain)
    out = tmp_path / name
    with zipfile.ZipFile(plain) as src, zipfile.ZipFile(out, "w") as dst:
        for item in src.infolist():
            if item.filename == "word/document.xml":
                if document_xml is not None:
                    dst.writestr(item, document_xml)
            else:
                dst.writestr(item, src.read(item))
    return out


W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
# A table nested 90 deep: each level is three elements (tbl, tr, tc), which passes lxml's default
# limit of 256
DEEP = ("<w:tbl><w:tr><w:tc>" * 90 + "<w:p/>" + "</w:tc></w:tr></w:tbl>" * 90)


@pytest.mark.parametrize("name, body, message, detail", [
    ("deep.docx", f"<w:document {W}><w:body>{DEEP}</w:body></w:document>".encode(),
     "XML can't be read", "XMLSyntaxError: Excessive depth"),
    ("malformed.docx", f"<w:document {W}><w:body><w:p>".encode(), "XML can't be read",
     "XMLSyntaxError"),
    ("missing.docx", None, "missing parts", "KeyError"),
], ids=["deep", "malformed", "missing"])
async def test_every_open_error_is_a_reject_with_its_own_message(tmp_path, name, body, message,
                                                                 detail):
    # The same file fails the same way again, so it fails at once and is not retried (Retry, or an
    # unknown exception). The library's text is in detail and __cause__.
    path = _rewritten(tmp_path, name, body)
    with pytest.raises(Reject, match=re.escape(message)) as caught:
        await ReadDocx().run(Context.for_file(path, SplitOptions()))
    assert caught.value.detail.startswith(detail) and caught.value.__cause__ is not None


async def test_an_ole_file_is_called_password_protected(tmp_path):
    path = tmp_path / "locked.docx"
    path.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 512)
    with pytest.raises(Reject, match="password-protected, or is an old .doc"):
        await ReadDocx().run(Context.for_file(path, SplitOptions()))


def test_announces_docx_with_split_options():
    a = ReadDocx().announcement()
    assert (a.id, a.kind, a.input_formats, a.uses_model) == (
        "read-docx.python-docx", "read", ["docx"], False)
    assert set(a.options_schema["properties"]) == {
        "splitter", "chunk_tokens", "chunk_size", "overlap"}


def _broken_table(tmp_path: Path, change) -> Path:
    """Returns a docx with one table whose document.xml is edited by change: a file that opens, but
    makes the library fail while it is read."""
    plain = tmp_path / "table.docx"
    d = docx.Document()
    t = d.add_table(rows=2, cols=2)
    for row in t.rows:
        for cell in row.cells:
            cell.text = "x"
    d.save(plain)
    out = tmp_path / "broken-table.docx"
    with zipfile.ZipFile(plain) as src, zipfile.ZipFile(out, "w") as dst:
        for item in src.infolist():
            data = src.read(item)
            if item.filename == "word/document.xml":
                data = change(data.decode()).encode()
            dst.writestr(item, data)
    return out


@pytest.mark.parametrize("change", [
    # A cell in the first row claims to merge with the row above, and there is none
    lambda xml: xml.replace("<w:tcPr>", "<w:tcPr><w:vMerge/>", 1),
    # The column span is not a number
    lambda xml: xml.replace("<w:tcPr>", '<w:tcPr><w:gridSpan w:val="abc"/>', 1),
], ids=["merge-without-a-row-above", "gridspan-not-a-number"])
async def test_broken_merge_marks_are_read_as_shown(tmp_path, change):
    # The file is not thrown away as a whole: a merge with nothing above gives the cell's own text,
    # and a span that is not a number gives one column
    out = await ReadDocx().run(Context.for_file(_broken_table(tmp_path, change), SplitOptions()))
    assert [c.text for c in out.chunks] == ["| x | x |\n| --- | --- |\n| x | x |"]


async def test_library_errors_while_reading_are_a_reject(tmp_path):
    # The section's header reference points to a relationship that does not exist. The file opens,
    # but python-docx fails when the header is read.
    d = docx.Document()
    d.add_paragraph("Body.")
    d.sections[0]._sectPr.add_headerReference(WD_HEADER_FOOTER.PRIMARY, "rId99")
    path = tmp_path / "header.docx"
    d.save(path)
    with pytest.raises(Reject, match="Can't read this Word file's contents") as caught:
        await ReadDocx().run(Context.for_file(path, SplitOptions()))
    assert caught.value.detail.startswith("KeyError") and caught.value.__cause__ is not None


async def test_our_own_bug_while_reading_is_not_a_reject(tmp_path, monkeypatch):
    # An error from this module's own code is not turned into a Reject: it is retried, and the
    # traceback stays in the log
    def broken(self, block):
        raise RuntimeError("bug in read_docx")

    monkeypatch.setattr(read_docx.DocxReader, "table", broken)
    path = _broken_table(tmp_path, lambda xml: xml)
    with pytest.raises(RuntimeError, match="bug in read_docx"):
        await ReadDocx().run(Context.for_file(path, SplitOptions()))


# Elements python-docx cannot create (content controls, text boxes, footnotes, list definitions) are
# made by inserting XML fragments
NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
      'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
      'xmlns:v="urn:schemas-microsoft-com:vml"')


def _el(xml: str):
    return parse_xml(re.sub(r"^<([\w:]+)", rf"<\1 {NS}", xml, count=1))


def _with_body(*blocks: str) -> docx.document.Document:
    d = docx.Document()
    body = d.element.body
    for xml in blocks:
        body.insert(len(body) - 1, _el(xml))  # before sectPr
    return d


def _p(text: str, num: tuple[str, str] | None = None, style: str | None = None) -> str:
    props = ""
    if style:
        props += f'<w:pStyle w:val="{style}"/>'
    if num:
        props += f'<w:numPr><w:ilvl w:val="{num[1]}"/><w:numId w:val="{num[0]}"/></w:numPr>'
    return f'<w:p><w:pPr>{props}</w:pPr><w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


def _set_numbering(d: docx.document.Document, xml: str) -> None:
    numbering = d.part.numbering_part.element
    for child in list(numbering):
        numbering.remove(child)
    for child in _el(f"<w:numbering>{xml}</w:numbering>"):
        numbering.append(child)


def _add_notes(d: docx.document.Document, kind: str, notes: str) -> None:
    blob = f"<w:{kind}s {NS}>{notes}</w:{kind}s>".encode()
    content_type, reltype = ((CT.WML_FOOTNOTES, RT.FOOTNOTES) if kind == "footnote"
                             else (CT.WML_ENDNOTES, RT.ENDNOTES))
    part = Part(PackURI(f"/word/{kind}s.xml"), content_type, blob, d.part.package)
    d.part.relate_to(part, reltype)


async def _read(tmp_path: Path, d: docx.document.Document) -> list:
    path = tmp_path / "built.docx"
    d.save(path)
    return (await ReadDocx().run(Context.for_file(path, SplitOptions()))).chunks


async def test_text_inside_wrappers_is_read_and_deleted_text_is_not(tmp_path):
    d = _with_body(
        "<w:sdt><w:sdtContent>" + _p("In a content control.") + "</w:sdtContent></w:sdt>",
        '<w:p><w:r><w:t xml:space="preserve">Kept </w:t></w:r>'
        '<w:ins w:id="1" w:author="a"><w:r><w:t xml:space="preserve">inserted </w:t></w:r></w:ins>'
        '<w:del w:id="2" w:author="a"><w:r><w:delText>deleted </w:delText></w:r></w:del>'
        '<w:smartTag w:uri="u" w:element="e">'
        '<w:r><w:t xml:space="preserve">tagged </w:t></w:r></w:smartTag>'
        '<w:fldSimple w:instr=" REF x "><w:r><w:t>field</w:t></w:r></w:fldSimple></w:p>',
        '<w:p><w:r><w:t xml:space="preserve">Name: </w:t></w:r>'
        "<w:sdt><w:sdtContent><w:r><w:t>Ada</w:t></w:r></w:sdtContent></w:sdt></w:p>",
        # An unfilled content control: placeholder text only
        "<w:sdt><w:sdtPr><w:showingPlcHdr/></w:sdtPr><w:sdtContent>"
        + _p("Click or tap here to enter text.") + "</w:sdtContent></w:sdt>",
    )
    chunks = await _read(tmp_path, d)
    assert [c.text for c in chunks] == [
        "In a content control.\n\nKept inserted tagged field\n\nName: Ada"]


async def test_a_text_box_follows_its_paragraph_once(tmp_path):
    box = "<w:txbxContent>" + _p("Inside the box.") + "</w:txbxContent>"
    d = _with_body(
        '<w:p><w:r><w:t>Anchor paragraph.</w:t></w:r><w:r><mc:AlternateContent>'
        f'<mc:Choice Requires="wps"><w:drawing>{box}</w:drawing></mc:Choice>'
        # Legacy copy of the same text
        f"<mc:Fallback><w:pict><v:textbox>{box}</v:textbox></w:pict></mc:Fallback>"
        "</mc:AlternateContent></w:r></w:p>",
        _p("Next."),
    )
    chunks = await _read(tmp_path, d)
    assert [c.text for c in chunks] == ["Anchor paragraph.\nInside the box.\n\nNext."]


async def test_a_table_in_a_cell_is_read_into_that_cell(tmp_path):
    def tc(inner: str) -> str:
        return f"<w:tc>{inner}</w:tc>"

    def tr(*cells: str) -> str:
        return "<w:tr>" + "".join(cells) + "</w:tr>"

    inner = "<w:tbl>" + tr(tc(_p("x")), tc(_p("1"))) + tr(tc(_p("y")), tc(_p("2"))) + "</w:tbl>"
    d = _with_body("<w:tbl>" + tr(tc(_p("Item")), tc(_p("Detail")))
                   + tr(tc(_p("A")), tc(inner + "<w:p/>")) + "</w:tbl>")
    chunks = await _read(tmp_path, d)
    assert [c.text for c in chunks] == ["| Item | Detail |\n| --- | --- |\n| A | x / 1; y / 2 |"]


async def test_merged_cells_repeat_down_but_not_across(tmp_path):
    # A vertical merge repeats, so every row keeps its context. A horizontal merge is within one
    # row, so only the first column has the value.
    d = docx.Document()
    t = d.add_table(rows=3, cols=3)
    for r, values in enumerate((("", "", "Q"), ("a", "b", ""), ("c", "d", ""))):
        for c, v in enumerate(values):
            t.cell(r, c).text = v
    t.cell(0, 0).merge(t.cell(0, 1)).text = "Wide"
    t.cell(1, 2).merge(t.cell(2, 2)).text = "Tall"
    chunks = await _read(tmp_path, d)
    assert [c.text for c in chunks] == [
        "| Wide |  | Q |\n| --- | --- | --- |\n| a | b | Tall |\n| c | d | Tall |"]


async def test_notes_follow_the_paragraph_that_cites_them(tmp_path):
    d = _with_body(
        '<w:p><w:r><w:t>Claim</w:t></w:r><w:r><w:footnoteReference w:id="1"/></w:r>'
        '<w:r><w:t xml:space="preserve"> and more</w:t></w:r>'
        '<w:r><w:endnoteReference w:id="1"/></w:r>'
        "<w:r><w:t>.</w:t></w:r></w:p>",
        '<w:p><w:r><w:t>Again</w:t></w:r><w:r><w:footnoteReference w:id="2"/></w:r></w:p>',
    )
    _add_notes(d, "footnote",
               # A separator footnote (w:type) is not text
               '<w:footnote w:type="separator" w:id="-1">'
               "<w:p><w:r><w:separator/></w:r></w:p></w:footnote>"
               '<w:footnote w:id="1"><w:p><w:r><w:footnoteRef/></w:r>'
               '<w:r><w:t xml:space="preserve"> Source one.</w:t></w:r></w:p></w:footnote>'
               '<w:footnote w:id="2">' + _p("Source two,") + _p("second paragraph.")
               + "</w:footnote>")
    _add_notes(d, "endnote", '<w:endnote w:id="1">' + _p("End note.") + "</w:endnote>")
    chunks = await _read(tmp_path, d)
    assert [c.text for c in chunks] == [(
        "Claim[^1] and more[^e1].\n\n[^1]: Source one.\n[^e1]: End note.\n\n"
        "Again[^2]\n\n[^2]: Source two, second paragraph.")]


def _lvl(ilvl: int, fmt: str, text: str, start: int | None = 1) -> str:
    first = f'<w:start w:val="{start}"/>' if start is not None else ""
    return (f'<w:lvl w:ilvl="{ilvl}">{first}<w:numFmt w:val="{fmt}"/>'
            f'<w:lvlText w:val="{text}"/></w:lvl>')


NUMBERING = "".join([
    '<w:abstractNum w:abstractNumId="0">' + _lvl(0, "decimal", "%1.") + _lvl(1, "decimal", "%1.%2")
    + _lvl(2, "lowerLetter", "(%3)") + "</w:abstractNum>",
    '<w:abstractNum w:abstractNumId="1">' + _lvl(0, "bullet", "•", None) + "</w:abstractNum>",
    '<w:abstractNum w:abstractNumId="2">' + _lvl(0, "upperRoman", "%1.", 3) + "</w:abstractNum>",
    '<w:abstractNum w:abstractNumId="3">' + _lvl(0, "decimal", "%1", 3)
    + _lvl(1, "decimal", "%1.%2") + "</w:abstractNum>",
    '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>',
    '<w:num w:numId="2"><w:abstractNumId w:val="1"/></w:num>',
    '<w:num w:numId="3"><w:abstractNumId w:val="0"/></w:num>',
    ('<w:num w:numId="4"><w:abstractNumId w:val="0"/>'
     '<w:lvlOverride w:ilvl="0"><w:startOverride w:val="1"/></w:lvlOverride></w:num>'),
    # The overridden level has no start
    '<w:num w:numId="5"><w:abstractNumId w:val="2"/><w:lvlOverride w:ilvl="0">'
    + _lvl(0, "upperRoman", "Part %1:", None) + "</w:lvlOverride></w:num>",
    '<w:num w:numId="6"><w:abstractNumId w:val="3"/></w:num>',
])


async def test_list_numbers_are_the_ones_word_draws(tmp_path):
    d = _with_body(
        _p("Scope", ("1", "0")), _p("Terms", ("1", "1")),
        _p("first", ("1", "2")), _p("second", ("1", "2")),
        _p("Rules", ("1", "1")),  # when an upper level advances, the level below restarts at a
        _p("third", ("1", "2")),
        _p("a bullet", ("2", "0")),
        _p("Fees", ("3", "0")),  # another list on the same abstractNum continues the count
        _p("Again", ("4", "0")),  # startOverride restarts it
        _p("Annex", ("5", "0")),  # an overridden level without a start keeps the definition's 3
        _p("Sub first", ("6", "1")),  # the unused upper level shows as its start value, 3
        _p("Top", ("6", "0")),  # and the next item at that level is 4
        _p("Plain", ("0", "0")),  # numId 0 is not a list
    )
    _set_numbering(d, NUMBERING)
    chunks = await _read(tmp_path, d)
    assert chunks[0].text.split("\n\n") == [
        "1. Scope", "1.1 Terms", "(a) first", "(b) second", "1.2 Rules", "(a) third", "- a bullet",
        "2. Fees", "1. Again", "Part III: Annex", "3.1 Sub first", "4 Top", "Plain"]


async def test_numbered_headings_carry_their_number(tmp_path):
    # The heading number comes from the style: Heading 2 writes only the level and inherits the list
    # from Heading 1, which it is based on
    d = docx.Document()
    h1, h2 = d.styles["Heading 1"], d.styles["Heading 2"]
    h1.element.get_or_add_pPr().append(
        _el('<w:numPr><w:ilvl w:val="0"/><w:numId w:val="6"/></w:numPr>'))
    h2.base_style = h1
    h2.element.get_or_add_pPr().append(_el('<w:numPr><w:ilvl w:val="1"/></w:numPr>'))
    d.add_heading("Introduction", 1)
    d.add_paragraph("Body.")
    d.add_heading("Background", 2)
    d.add_paragraph("More.")
    _set_numbering(d, NUMBERING)
    chunks = await _read(tmp_path, d)
    assert [(c.text, c.metadata) for c in chunks] == [
        ("# 3 Introduction\n\nBody.", {"heading": "3 Introduction", **EST}),
        ("## 3.1 Background\n\nMore.", {"heading": "3.1 Background", **EST}),
    ]


async def test_a_table_of_contents_is_left_out(tmp_path):
    # Headings already name their sections. Lines with a TOC style and the TOC content control are
    # left out.
    d = docx.Document()
    d.styles.add_style("toc 1", WD_STYLE_TYPE.PARAGRAPH)
    d.add_paragraph("Introduction\t1", style="toc 1")
    d.add_heading("Introduction", 1)
    d.add_paragraph("Body.")
    d.element.body.insert(0, _el(
        '<w:sdt><w:sdtPr><w:docPartObj><w:docPartGallery w:val="Table of Contents"/></w:docPartObj>'
        "</w:sdtPr><w:sdtContent>" + _p("Contents") + _p("Introduction 1")
        + "</w:sdtContent></w:sdt>"))
    chunks = await _read(tmp_path, d)
    assert [(c.text, c.metadata) for c in chunks] == [
        ("# Introduction\n\nBody.", {"heading": "Introduction", **EST})]


@pytest.mark.parametrize("n, fmt, shown", [
    (14, "lowerRoman", "xiv"), (14, "upperRoman", "XIV"), (27, "lowerLetter", "aa"),
    (2, "upperLetter", "B"), (7, "decimalZero", "07"), (11, "ordinal", "11th"),
    (22, "ordinal", "22nd"),
    (2, "ganada", "나"), (3, "chosung", "ㄷ"), (1, "decimalEnclosedCircle", "①"),
    (5, "someNewFormat", "5"),  # an unknown format falls back to Arabic numerals
])
def test_number_formats(n, fmt, shown):
    assert format_number(n, fmt) == shown


def _long(path: Path, paragraphs: int, pages: int | None = None) -> None:
    """Writes a long docx of equal-length paragraphs. With pages, Pages in docProps/app.xml is set
    to that value."""
    d = docx.Document()
    d.add_heading("Report", 1)
    for i in range(paragraphs):
        d.add_paragraph(f"Paragraph {i} " + "words in the body of the report " * 12)
    d.sections[0].header.paragraphs[0].text = "ACME Corp"
    d.save(path)
    if pages is not None:
        with zipfile.ZipFile(path) as src:
            items = [(i, src.read(i)) for i in src.infolist()]
        with zipfile.ZipFile(path, "w") as dst:
            for item, data in items:
                if item.filename == "docProps/app.xml":
                    data = re.sub(rb"<Pages>\d+</Pages>", f"<Pages>{pages}</Pages>".encode(), data)
                    if b"<Pages>" not in data:
                        tag = f"<Pages>{pages}</Pages></Properties>".encode()
                        data = data.replace(b"</Properties>", tag)
                dst.writestr(item, data)


async def test_a_long_docx_gets_estimated_pages_with_headers_on_the_last(tmp_path):
    path = tmp_path / "long.docx"
    _long(path, 120)  # about 47,000 characters: some 25 pages by length
    out = await ReadDocx().run(Context.for_file(path, SplitOptions()))
    body, margins = out.chunks[:-1], out.chunks[-1]
    assert body[0].page == 1 and 20 <= body[-1].page <= 30
    assert [c.page for c in body] == sorted(c.page for c in body)
    assert all(c.metadata["page_estimated"] for c in out.chunks)
    assert (margins.metadata["heading"], margins.page) == ("Headers and footers", body[-1].page)


async def test_word_page_count_is_used_when_it_fits_the_length(tmp_path):
    path = tmp_path / "long.docx"
    _long(path, 120, pages=40)  # within twice the 25 pages by length: Word's 40 is used
    out = await ReadDocx().run(Context.for_file(path, SplitOptions()))
    assert 36 <= out.chunks[-2].page <= 40
    _long(path, 120, pages=1)  # a stale 1 page from the last save is discarded: length decides
    out = await ReadDocx().run(Context.for_file(path, SplitOptions()))
    assert 20 <= out.chunks[-2].page <= 30
