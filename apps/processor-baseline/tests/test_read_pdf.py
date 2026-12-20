"""read-pdf.pypdfium2: page texts, pages without text, the view flag, broken and locked files, and
PDFium called from many threads."""

import asyncio
from pathlib import Path

import pytest
from processor_baseline.read_pdf import ReadPdf
from reportlab.pdfgen.canvas import Canvas

from sergo_processor import page_view, pdf
from sergo_processor.processor import Context, Document, Reject, SplitOptions


def _pdf(path: Path, texts: list[str]) -> None:
    """Writes a PDF with one line of text per page. "" is a blank page with nothing on it, and
    "#rect" a page with one rectangle and no text (a picture-only page)."""
    c = Canvas(str(path))
    for t in texts:
        if t == "#rect":
            c.rect(100, 300, 300, 200, fill=1)
        elif t:
            c.drawString(72, 720, t)
        c.showPage()
    c.save()


async def test_pdf_pages_and_empty_page_warning(tmp_path):
    pdf = tmp_path / "a.pdf"
    _pdf(pdf, ["first page text", "#rect", "", "fourth page text"])
    out = await ReadPdf().run(Context.for_file(pdf, SplitOptions()))
    # Pages without text stay as empty pieces and carry the view flag. They are left out of the
    # index (output.to_chunks). A picture-only page has to be viewed, a blank page does not.
    assert [(c.page, c.text) for c in out.chunks] == [
        (1, "first page text"), (2, ""), (3, ""), (4, "fourth page text")]
    assert [c.metadata["view"] for c in out.chunks] == [False, True, False, False]
    assert out.chunks[0].metadata == {
        "chars": 15, "figure": 0.0, "paths": 0, "objects": 1, "view": False}
    assert out.chunks[2].metadata["objects"] == 0
    assert out.warnings == ["2 of 4 pages have no text"]


def test_needs_view_rule():
    P = pdf.PageProfile
    # No text, objects not counted
    assert page_view.needs_view(0, P(0, 0.0, 0), text_layer_only=False)
    # Text objects, no characters
    assert page_view.needs_view(0, P(0, 0.0, 0, 4), text_layer_only=False)
    # A blank page
    assert not page_view.needs_view(0, P(0, 0.0, 0, 0), text_layer_only=False)
    # Much text and a watermark
    assert not page_view.needs_view(1800, P(1, 0.14, 5), text_layer_only=False)
    # An OCRed scan or a background picture
    assert not page_view.needs_view(500, P(2, 1.0, 0), text_layer_only=False)
    # The picture is the content, little text
    assert page_view.needs_view(130, P(1, 1.0, 30), text_layer_only=False)
    # A half-page chart
    assert page_view.needs_view(530, P(1, 0.4, 59), text_layer_only=False)
    # A table: the text layer loses the structure
    assert page_view.needs_view(1700, P(0, 0.0, 8000), text_layer_only=True)
    # A transcription keeps the table
    assert not page_view.needs_view(1700, P(0, 0.0, 8000), text_layer_only=False)


async def test_pdf_no_text_is_empty_and_broken_is_rejected(tmp_path):
    pdf = tmp_path / "blank.pdf"
    _pdf(pdf, ["", ""])
    out = await ReadPdf().run(Context.for_file(pdf, SplitOptions()))
    assert out.chunks == [] and out.warnings[0].startswith("No text layer")
    # The PDF rendition of an office file is not called "scanned"
    copy = Document("t", "a.xls", None, "originals/t/a.xls")
    out = await ReadPdf().run(Context.for_file(pdf, SplitOptions(), document=copy))
    assert out.warnings == ["No text in the file"]
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"not a pdf")
    with pytest.raises(Reject, match="Can't open this PDF") as caught:
        await ReadPdf().run(Context.for_file(broken, SplitOptions()))
    assert caught.value.detail  # the library's text goes to the log, not the screen
    empty = tmp_path / "empty.pdf"
    empty.write_bytes(b"")
    with pytest.raises(Reject, match="The file is empty"):
        await ReadPdf().run(Context.for_file(empty, SplitOptions()))
    locked = tmp_path / "locked.pdf"
    c = Canvas(str(locked), encrypt="pw")
    c.drawString(72, 720, "secret")
    c.save()
    with pytest.raises(Reject, match="password-protected"):
        await ReadPdf().run(Context.for_file(locked, SplitOptions()))


async def test_pdf_calls_from_many_threads(tmp_path):
    # PDFium is not thread-safe. Every slot calls it through to_thread, so the pdf module has to
    # serialize the calls with a lock.
    path = tmp_path / "a.pdf"
    _pdf(path, [f"page {n}" for n in range(1, 9)])
    calls = [asyncio.to_thread(pdf.page_png, path, n % 8 + 1, 72, 1568) for n in range(16)]
    calls += [asyncio.to_thread(pdf.page_texts, path) for _ in range(8)]
    calls += [asyncio.to_thread(pdf.page_pdf, path, n % 8 + 1) for n in range(8)]
    out = await asyncio.gather(*calls)
    assert all(o for o in out) and out[16] == [f"page {n}" for n in range(1, 9)]


def test_announces_pdf_with_split_options():
    a = ReadPdf().announcement()
    assert a.id == "read-pdf.pypdfium2" and a.version.startswith("1.2+pypdfium2")
    assert (a.kind, a.input_formats, a.output_format, a.uses_model) == (
        "read", ["pdf"], None, False)
    assert set(a.options_schema["properties"]) == {
        "splitter", "chunk_tokens", "chunk_size", "overlap"}
