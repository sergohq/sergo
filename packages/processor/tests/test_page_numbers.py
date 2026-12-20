"""Pages for chunks without pages (page_numbers): estimating, matching against the PDF rendition, and
moving chunks to its pages once it exists, whichever of the process and render jobs ends later."""

import io
import os
from datetime import timedelta

import psycopg
import pytest
from sqlalchemy import text

from sergo_processor import job as jobs
from sergo_processor import page_numbers, pdf, queue
from sergo_processor.contract import Host
from sergo_processor.processor import Chunks, Context, File, Piece, Processor
from sergo_processor.storage import FsStore

BODY = [
    "Introduction to the regional water supply plan and its main goals for the coming decade",
    "Reservoir capacity has fallen below the safe level in three of the last five summers",
    "The council proposes a new treatment plant north of the river with shared funding",
    "Short heading",
]


def _pdf(page_lines: list[list[str]]) -> bytes:
    """The smallest PDF with a few lines of text per page, for tests. PDFium drops text beyond the
    page width, so the text is split into lines."""
    n = len(page_lines)
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(n))
    objs = ["<< /Type /Catalog /Pages 2 0 R >>",
            f"<< /Type /Pages /Kids [{kids}] /Count {n} >>",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, lines in enumerate(page_lines):
        stream = "BT /F1 9 Tf 20 700 Td 12 TL " + " T* ".join(f"({t}) Tj" for t in lines) + " ET"
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                    f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>")
        objs.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    out, offsets = b"%PDF-1.4\n", []
    for i, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{obj}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


# The rendition: the first two on page one, the third and a short heading on page two
PDF_PAGES = [[BODY[0], BODY[1]], [BODY[2], BODY[3]]]


def test_estimate_uses_word_pages_when_they_fit_the_length():
    pieces = [Piece("x" * 1857) for _ in range(10)]  # 10 pages by character count
    estimated = page_numbers.estimate_pages(pieces, word_pages=5)
    assert [p.page for p in estimated] == [1, 1, 2, 2, 3, 3, 4, 4, 5, 5]
    assert all(p.metadata[page_numbers.ESTIMATED] for p in page_numbers.estimate_pages(pieces, word_pages=5))


@pytest.mark.parametrize("word_pages", [None, 1, 40])
def test_estimate_falls_back_to_length_when_word_pages_are_off(word_pages):
    # when Word stored 1 page (not refreshed on save) or over four times too many, use the character
    # count, so a long document does not collapse into one page
    pieces = [Piece("x" * 1857) for _ in range(10)]
    assert [p.page for p in page_numbers.estimate_pages(pieces, word_pages)] == list(range(1, 11))


def test_estimate_keeps_metadata_and_handles_nothing():
    (piece,) = page_numbers.estimate_pages([Piece("short", metadata={"heading": "H"})])
    assert (piece.page, piece.metadata) == (1, {"heading": "H", page_numbers.ESTIMATED: True})
    assert page_numbers.estimate_pages([]) == []


def test_match_finds_each_chunk_in_order_and_fills_the_rest():
    chunks = ["# 1. " + BODY[0], BODY[1] + "[^1]\n[^1]: a note", BODY[2], "| x |", BODY[3]]
    # "| x |" has no words to look for and takes the page of the chunk before it; the short heading
    # is found by its first six words
    assert page_numbers.match_pages(chunks, [" ".join(p) for p in PDF_PAGES]) == [1, 1, 2, 2, 2]


def test_match_gives_up_when_most_chunks_are_missing():
    missing = ["nothing like this text in the copy at all here", BODY[0]]
    assert page_numbers.match_pages(missing, ["other", "and another"]) is None


def test_match_puts_everything_on_a_one_page_copy():
    # with only a few words there is nothing to look for, but a one-page rendition puts all on page 1
    assert page_numbers.match_pages(["# Budget\n\nwhiskey marker"], ["Budget whiskey marker"]) == [1]


class Paged(Processor):
    """A stand-in for reading a format without pages: each chunk gets an estimated page."""

    id = "read-docx.test"
    version = "1"
    name = "Test docx"
    input_formats = ("docx",)

    async def run(self, ctx: Context) -> Chunks:
        return Chunks(page_numbers.estimate_pages([Piece(t) for t in BODY]))


class PdfMaker(Processor):
    id = "convert-office.test"
    version = "1"
    name = "Test converter"
    input_formats = ("docx",)
    output_format = "pdf"

    async def run(self, ctx: Context) -> File:
        out = ctx.workdir / "out.pdf"
        out.write_bytes(_pdf(PDF_PAGES))
        return File(out, page_count=2)


@pytest.fixture
async def host(db, tmp_path):
    procs = [Paged(), PdfMaker()]
    host = Host(db, FsStore(tmp_path / "store"), image="test", work_dir=tmp_path / "work",
                lease=timedelta(seconds=3),
                retry_backoff=(timedelta(0),))
    await host.join([p.announcement() for p in procs], slots=2)
    host.procs = {p.id: p for p in procs}
    yield host
    await host.leave()


async def _upload(host, doc_id):
    key = f"originals/{doc_id}/a.docx"
    host.store.put(key, io.BytesIO(b"docx bytes"))
    async with host.db.begin() as conn:
        await conn.execute(
            text("INSERT INTO documents (id, name, original_path) VALUES (:id, 'a.docx', :p)"),
            {"id": doc_id, "p": key})


async def _run(host, processor_id):
    while handle := await host.claim([processor_id]):
        await jobs.run(handle, host.procs[processor_id])


async def _pages(db, doc_id):
    async with db.connect() as conn:
        rows = await conn.execute(
            text("SELECT metadata FROM chunks WHERE document_id = :d ORDER BY id"), {"d": doc_id})
        return [(m["page"], m.get(page_numbers.ESTIMATED, False)) for (m,) in rows]


async def test_chunks_first_then_the_pdf_copy(db, host):
    await _upload(host, "d1")
    async with db.begin() as conn:
        await queue.submit(conn, "d1", queue.Work("read-docx.test", None, None))
        await queue.request_rendition(conn, "d1", "docx", "pdf", speculative=True)
    await _run(host, "read-docx.test")
    assert await _pages(db, "d1") == [(1, True)] * 4  # before the rendition: estimated (a short text is one page)
    await _run(host, "convert-office.test")
    assert await _pages(db, "d1") == [(1, False), (1, False), (2, False), (2, False)]


async def test_the_pdf_copy_first_then_chunks(db, host):
    await _upload(host, "d1")
    async with db.begin() as conn:
        await queue.request_rendition(conn, "d1", "docx", "pdf")
    await _run(host, "convert-office.test")
    async with db.begin() as conn:
        await queue.submit(conn, "d1", queue.Work("read-docx.test", None, None))
    await _run(host, "read-docx.test")
    assert await _pages(db, "d1") == [(1, False), (1, False), (2, False), (2, False)]


async def test_a_chunk_rewritten_meanwhile_is_left_alone(db, host, monkeypatch):
    # chunks reprocessed between the read and the update (the text changed) are left alone: the new
    # chunks keep their estimated pages
    await _upload(host, "d1")
    async with db.begin() as conn:
        await queue.submit(conn, "d1", queue.Work("read-docx.test", None, None))
        await queue.request_rendition(conn, "d1", "docx", "pdf", speculative=True)
    await _run(host, "read-docx.test")
    read = pdf.page_texts

    def rewrite_then_read(path):  # the chunks are rewritten while the rendition is being read (in a thread)
        url = os.environ["SERGO_TEST_DATABASE_URL"].replace("postgresql+psycopg", "postgresql")
        with psycopg.connect(url) as conn:
            conn.execute("UPDATE chunks SET text = 'rewritten' WHERE id = 'd1:00002'")
        return read(path)

    monkeypatch.setattr(pdf, "page_texts", rewrite_then_read)
    await _run(host, "convert-office.test")
    assert await _pages(db, "d1") == [(1, False), (1, False), (1, True), (2, False)]
