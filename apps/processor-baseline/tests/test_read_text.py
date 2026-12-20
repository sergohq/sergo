"""read-text.plain: decoding (UTF-8, then CP949, then with replacement) and estimated pages."""

from processor_baseline.read_text import ReadText

from sergo_processor.processor import Context, SplitOptions


async def test_text_decodes_cp949_and_splits(tmp_path):
    f = tmp_path / "k.txt"
    f.write_bytes("한글 문서\r\n둘째 줄".encode("cp949"))
    out = await ReadText().run(Context.for_file(f, SplitOptions()))
    assert [c.text for c in out.chunks] == ["한글 문서\n둘째 줄"]
    assert out.warnings == []

    g = tmp_path / "bad.md"
    g.write_bytes(b"\xff\xfe\xfd ok")
    out = await ReadText().run(Context.for_file(g, SplitOptions(chunk_size=200)))
    assert out.warnings and "replaced" in out.warnings[0]


async def test_long_text_gets_estimated_pages(tmp_path):
    # With a single page, a long text would be handled as one block by everything that reads a
    # document page by page. Pages are estimated from the character position.
    f = tmp_path / "long.txt"
    f.write_text("\n\n".join(f"Paragraph {i}. " + "Some words of plain text. " * 20
                             for i in range(60)))
    out = await ReadText().run(Context.for_file(f, SplitOptions()))
    assert out.chunks[0].page == 1 and out.chunks[-1].page >= 15
    assert all(c.metadata == {"page_estimated": True} for c in out.chunks)


def test_announces_txt_and_md():
    t = ReadText().announcement()
    assert (t.id, t.input_formats) == ("read-text.plain", ["txt", "md"])
