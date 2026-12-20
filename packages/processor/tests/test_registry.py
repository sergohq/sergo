import pytest
from sqlalchemy import text

from sergo_processor import queue, registry
from sergo_processor.registry import Announcement, Instance, NoProcessor

SCHEMA = {"type": "object"}
PDF = Announcement("read-pdf.pypdfium2", "1", "read", "PDF text layer", ["pdf"], options_schema=SCHEMA)
PDF2 = Announcement("read-pdf.pdfplumber", "1", "read", "pdfplumber", ["pdf"], options_schema=SCHEMA)
TEXT = Announcement("read-text.plain", "1", "read", "Plain text", ["txt", "md"], options_schema=SCHEMA)
OFFICE = Announcement("convert-office.libreoffice", "1", "convert", "LibreOffice", ["pptx", "docx"], "pdf")
OFFICE2 = Announcement("convert-office.other", "1", "convert", "Other", ["docx"], "pdf")


def test_format_of():
    assert registry.format_of("Deck.PPTX", None) == "pptx"
    assert registry.format_of("noext", "application/pdf") == "pdf"
    assert registry.format_of("noext", "text/plain; charset=utf-8") == "txt"
    with pytest.raises(NoProcessor):
        registry.format_of("noext", None)
    with pytest.raises(NoProcessor):
        registry.format_of(".hidden", None)


async def test_announce_updates(db):
    await registry.announce(db, [PDF])
    await registry.announce(db, [Announcement(
        PDF.id, "2", "read", "PDF text", ["pdf", "xps"], uses_model=True, default_input_tokens_per_page=10)])
    async with db.connect() as conn:
        row = (await conn.execute(text(
            "SELECT version, kind, name, input_formats, output_format, uses_model, default_input_tokens_per_page "
            "FROM processors"))).one()
    assert tuple(row) == ("2", "read", "PDF text", ["pdf", "xps"], None, True, 10)


async def test_announce_keeps_the_last_image(db):
    async def image():
        async with db.connect() as conn:
            return (await conn.execute(text("SELECT image FROM processors"))).scalar_one()

    await registry.announce(db, [PDF], image="baseline")
    assert await image() == "baseline"
    # when another image announces the same processor the later one wins; without an image the
    # stored value stays
    await registry.announce(db, [PDF], image="gpu")
    await registry.announce(db, [PDF])
    assert await image() == "gpu"


async def test_read_as_for(db):
    await registry.announce(db, [PDF, TEXT, OFFICE])
    async with db.begin() as conn:
        # the original if accepted, otherwise an accepted format a converter can make
        assert await registry.read_as_for(conn, PDF.id, "pdf") is None
        assert await registry.read_as_for(conn, PDF.id, "pdf", "pdf") is None
        assert await registry.read_as_for(conn, PDF.id, "pptx") == "pdf"
        assert await registry.read_as_for(conn, PDF.id, "pptx", "pdf") == "pdf"
        with pytest.raises(NoProcessor, match="cannot read .xlsx: no conversion"):
            await registry.read_as_for(conn, PDF.id, "xlsx")
        with pytest.raises(NoProcessor, match="does not read .pdf"):
            await registry.read_as_for(conn, TEXT.id, "docx", "pdf")
        with pytest.raises(NoProcessor, match="does not read .docx"):
            await registry.read_as_for(conn, PDF.id, "docx", "docx")
        with pytest.raises(NoProcessor, match="converts files"):
            await registry.read_as_for(conn, OFFICE.id, "pptx")
        with pytest.raises(NoProcessor, match="has not announced"):
            await registry.read_as_for(conn, "nobody/here", "pdf")


async def test_instances_alive_prune_and_leave(db):
    a = Instance("host:1", "baseline", [PDF.id, TEXT.id], 4)
    b = Instance("host:2", "libreoffice", [OFFICE.id], 2)
    await registry.heartbeat(db, a)
    await registry.heartbeat(db, b)
    async with db.connect() as conn:
        assert await registry.alive(conn) == {PDF.id, TEXT.id, OFFICE.id}

    # a silent instance drops out of alive, and after a day another instance's heartbeat deletes it
    async with db.begin() as conn:
        await conn.execute(text(
            "UPDATE processor_instances SET last_seen_at = now() - interval '4 minutes' WHERE id = 'host:2'"
        ))
        assert await registry.alive(conn) == {PDF.id, TEXT.id}
        await conn.execute(text(
            "UPDATE processor_instances SET last_seen_at = now() - interval '2 days' WHERE id = 'host:2'"
        ))
    await registry.heartbeat(db, a)
    async with db.connect() as conn:
        ids = (await conn.execute(text("SELECT id FROM processor_instances"))).scalars().all()
    assert ids == ["host:1"]

    # a deleted row comes back with the next heartbeat
    await registry.heartbeat(db, b)
    await registry.leave(db, "host:1")
    async with db.connect() as conn:
        assert await registry.alive(conn) == {OFFICE.id}


async def test_route_render(db):
    await registry.announce(db, [PDF, OFFICE, OFFICE2])
    async with db.begin() as conn:
        assert await registry.route_render(conn, "pptx", "pdf") == OFFICE.id
        with pytest.raises(NoProcessor, match="Ambiguous converter for .docx"):
            await registry.route_render(conn, "docx", "pdf")
        with pytest.raises(NoProcessor, match="No conversion from .docx to .md"):
            await registry.route_render(conn, "docx", "md")
    # several candidates narrow to the alive ones; a sole candidate is chosen even when down
    await registry.heartbeat(db, Instance("host:1", "other", [OFFICE2.id], 1))
    async with db.begin() as conn:
        assert await registry.route_render(conn, "docx", "pdf") == OFFICE2.id
        assert await registry.route_render(conn, "pptx", "pdf") == OFFICE.id


async def test_remove_fails_waiting_jobs(db):
    await registry.announce(db, [PDF])
    async with db.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO processor_jobs (document_id, processor_id, status) VALUES "
                "('d1', 'read-pdf.pypdfium2', 'queued'), ('d2', 'read-pdf.pypdfium2', 'done'), "
                "('d3', 'read-pdf.pypdfium2', 'waiting')"
            )
        )
        await queue.remove_processor(conn, PDF.id)
        rows = (
            await conn.execute(
                text("SELECT document_id, status, error FROM processor_jobs ORDER BY 1")
            )
        ).all()
        left = (await conn.execute(text("SELECT count(*) FROM processors"))).scalar_one()
    assert [tuple(r) for r in rows] == [
        ("d1", "failed", "Processor removed"),
        ("d2", "done", None),
        ("d3", "failed", "Processor removed"),
    ]
    assert left == 0


async def test_remove_converter_fails_jobs_waiting_on_it(db):
    await registry.announce(db, [PDF, OFFICE])
    async with db.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO processor_jobs "
                "  (document_id, kind, processor_id, rendition_format, status, model_api_key) "
                "VALUES ('d1', 'render', 'convert-office.libreoffice', 'pdf', 'queued', NULL), "
                "       ('d1', 'process', 'read-pdf.pypdfium2', 'pdf', 'waiting', 'sealed')"
            )
        )
        await queue.remove_processor(conn, OFFICE.id)
        rows = (
            await conn.execute(
                text("SELECT kind, status, error, model_api_key FROM processor_jobs ORDER BY id")
            )
        ).all()
    # a process job left waiting for a removed converter would make reprocessing raise
    # AlreadyProcessing
    assert [tuple(r) for r in rows] == [
        ("render", "failed", "Processor removed", None),
        ("process", "failed", "Conversion to .pdf failed: Processor removed", None),
    ]
