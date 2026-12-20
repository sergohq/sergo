import io

import pypdfium2 as pdfium
import pytest

from sergo_processor import pdf
from sergo_processor.processor import Reject


def blank_pdf(tmp_path, pages: int):
    doc = pdfium.PdfDocument.new()
    for _ in range(pages):
        doc.new_page(200, 200)
    out = io.BytesIO()
    doc.save(out)
    doc.close()
    path = tmp_path / "blank.pdf"
    path.write_bytes(out.getvalue())
    return path


def test_whole_document_reads_stop_past_the_page_limit(tmp_path, monkeypatch):
    path = blank_pdf(tmp_path, 4)
    assert len(pdf.page_texts(path)) == 4
    monkeypatch.setattr(pdf, "MAX_PAGES", 3)
    for read in (pdf.page_texts, pdf.page_profiles, pdf.page_texts_and_profiles):
        with pytest.raises(Reject, match="4 pages — the limit is 3"):
            read(path)
    # Single-page reads are not limited: a page view or a page count does not walk the document
    assert pdf.page_count(path) == 4 and pdf.page_text(path, 4) == ""


def test_whole_document_reads_stop_past_the_time_limit(tmp_path, monkeypatch):
    path = blank_pdf(tmp_path, 2)
    monkeypatch.setattr(pdf, "MAX_SECONDS", -1)
    with pytest.raises(Reject, match="took longer than") as e:
        pdf.page_texts_and_profiles(path)
    assert e.value.detail == "stopped at page 1 of 2"
