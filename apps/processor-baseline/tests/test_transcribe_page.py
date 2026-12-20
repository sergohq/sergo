"""transcribe-page.llm: pages sent one by one, finished pages skipped on a retry, the ladder for
cut-off and empty replies, pictures when PDFs are not taken, refusals, and the view verdict. The
model call (adapters.read_page) is replaced by a function."""

import base64
import io

import pypdfium2 as pdfium
import pytest
from PIL import Image
from processor_baseline.llm import adapters
from processor_baseline.llm.transcribe_page import (
    _NOTHING,
    PROMPT,
    TranscribeOptions,
    TranscribePage,
    _chunks,
    _page_png,
    _part_result,
)
from reportlab.pdfgen.canvas import Canvas

from sergo_processor.processor import Context, Model, PartResult, Reject

MODEL = Model("m1", "fake", "openai", "http://fake/v1", "fake")


def _pdf(path, n):
    c = Canvas(str(path))
    for i in range(n):
        c.drawString(72, 720, f"page {i + 1}")
        c.showPage()
    c.save()
    return path


def _ctx(tmp_path, n, done=None, record=None, **opts):
    async def progress(page, result):
        record.append(page)
    return Context.for_file(_pdf(tmp_path / "a.pdf", n), TranscribeOptions(**opts), model=MODEL,
                            done_parts=done or {}, progress=progress)


async def test_reads_each_page_skips_finished_and_keeps_refusals_as_warnings(tmp_path,
                                                                             monkeypatch):
    sent = []

    async def read_page(model, part, prompt, max_tokens):
        sent.append(part)
        n = len(sent) + 1  # page 1 is already done
        return adapters.Reply(f"text {n}", 100, 20, refused=n == 3)

    monkeypatch.setattr(adapters, "read_page", read_page)
    record = []
    ctx = _ctx(tmp_path, 3, done={1: PartResult("text 1", page=1)}, record=record)
    out = await TranscribePage().run(ctx)
    assert record == [2, 3] and [p.kind for p in sent] == ["pdf", "pdf"]
    # What was sent is a one-page PDF that holds only that page
    one = pdfium.PdfDocument(base64.b64decode(sent[0].data))
    assert len(one) == 1 and "page 2" in one[0].get_textpage().get_text_bounded()
    one.close()
    text = " ".join(c.text for c in out.chunks)
    # The declined page 3 is an empty result. The finished page 1 is not sent again: only its stored
    # result is used.
    assert "text 1" in text and "text 2" in text and "text 3" not in text
    assert out.warnings == ["Page 3 was declined by the model"]


async def test_too_many_refusals_fail_the_job(tmp_path, monkeypatch):
    async def read_page(model, part, prompt, max_tokens):
        return adapters.Reply("", 100, 0, refused=True)

    monkeypatch.setattr(adapters, "read_page", read_page)
    with pytest.raises(Reject, match="declined 2 of 2"):
        await TranscribePage().run(_ctx(tmp_path, 2, record=[]))


async def test_needs_a_model(tmp_path):
    ctx = _ctx(tmp_path, 1, record=[])
    ctx = Context(ctx.document, ctx.source, "pdf", ctx.options, tmp_path)
    with pytest.raises(Reject, match="No model"):
        await TranscribePage().run(ctx)


def test_announces_pdf_with_ai_options():
    a = TranscribePage().announcement()
    assert (a.id, a.input_formats, a.uses_model) == ("transcribe-page.llm", ["pdf"], True)
    assert (a.default_input_tokens_per_page, a.default_output_tokens_per_page) == (3100, 1200)
    assert ({"send_as", "dpi", "max_tokens", "refusal_limit", "prompt"}
            <= set(a.options_schema["properties"]))
    assert a.version.startswith("2.3+prompt5+pypdfium2")


async def test_cut_or_empty_pdf_answer_tries_pdf_again_then_a_picture(tmp_path, monkeypatch):
    sent = []

    async def read_page(model, part, prompt, max_tokens):
        sent.append(part.kind)
        if part.kind == "pdf":
            first = len(sent) == 1
            return adapters.Reply("· · · ·" if first else "", 3000, 16000, cut=first)
        return adapters.Reply("```markdown\n# Contents\n```", 2600, 900)

    monkeypatch.setattr(adapters, "read_page", read_page)
    ctx = _ctx(tmp_path, 1, record=[])
    out = await TranscribePage().run(ctx)
    assert sent == ["pdf", "pdf", "png"]
    # The wrapping code fence is taken off
    assert [c.text for c in out.chunks] == ["# Contents"] and out.warnings == []


async def test_usage_of_every_try_is_kept(tmp_path, monkeypatch):
    async def read_page(model, part, prompt, max_tokens):
        return adapters.Reply("" if part.kind == "pdf" else "text", 100, 10)

    monkeypatch.setattr(adapters, "read_page", read_page)
    parts = []

    async def progress(page, result):
        parts.append(result)

    ctx = _ctx(tmp_path, 1, record=[])
    ctx = Context(ctx.document, ctx.source, "pdf", ctx.options, tmp_path, model=MODEL,
                  progress=progress)
    await TranscribePage().run(ctx)
    assert (parts[0].input_tokens, parts[0].output_tokens) == (300, 30)


async def test_still_cut_after_every_try_keeps_the_text_with_a_warning(tmp_path, monkeypatch):
    async def read_page(model, part, prompt, max_tokens):
        return adapters.Reply("partial", 100, 10, cut=True)

    monkeypatch.setattr(adapters, "read_page", read_page)
    out = await TranscribePage().run(_ctx(tmp_path, 1, record=[]))
    assert [c.text for c in out.chunks] == ["partial"]
    assert out.warnings == ["Page 1 was cut off at the output limit"]


async def test_a_model_without_pdf_input_gets_pictures_for_the_rest_of_the_job(tmp_path,
                                                                               monkeypatch):
    sent = []

    async def read_page(model, part, prompt, max_tokens):
        sent.append(part.kind)
        if part.kind == "pdf":
            raise adapters.NotAccepted("no pdf")
        return adapters.Reply("text", 100, 10)

    monkeypatch.setattr(adapters, "read_page", read_page)
    out = await TranscribePage().run(_ctx(tmp_path, 2, record=[]))
    assert sent == ["pdf", "png", "png"]
    assert out.warnings == ["The model didn't take PDF pages — sent pictures from page 1 on"]


async def test_send_as_png_and_page_numbers_in_the_prompt(tmp_path, monkeypatch):
    seen = []

    async def read_page(model, part, prompt, max_tokens):
        seen.append((part.kind, prompt))
        return adapters.Reply("text", 100, 10)

    monkeypatch.setattr(adapters, "read_page", read_page)
    ctx = _ctx(tmp_path, 2, record=[], send_as="png", prompt="p{page}/{total}")
    await TranscribePage().run(ctx)
    assert seen == [("png", "p1/2"), ("png", "p2/2")]


def test_picture_is_200_dpi_with_the_long_side_capped(tmp_path):
    c = Canvas(str(tmp_path / "a.pdf"))
    # A4 is 2339 px at 200 dpi, so it is scaled down. The small page is not enlarged: it stays at
    # 200 dpi.
    for size in ((595, 842), (200, 100)):
        c.setPageSize(size)
        c.showPage()
    c.save()

    def size(n):
        png = base64.b64decode(_page_png(tmp_path / "a.pdf", n, 200, 1568))
        return Image.open(io.BytesIO(png)).size

    assert max(size(1)) == 1568
    assert size(2) == (556, 278)


def test_default_prompt_comes_from_its_file():
    assert PROMPT.startswith("Convert this PDF page (page {page} of {total})")
    assert TranscribeOptions().prompt == PROMPT


async def test_visual_line_marks_the_page_and_is_stripped_from_the_text(tmp_path, monkeypatch):
    replies = {1: "text 1\n<!-- sergo: visual=yes -->", 2: "text 2\n<!-- sergo: visual=no -->",
               3: "text 3"}
    n = [0]

    async def read_page(model, part, prompt, max_tokens):
        n[0] += 1
        return adapters.Reply(replies[n[0]], 10, 5)

    monkeypatch.setattr(adapters, "read_page", read_page)
    record = []
    out = await TranscribePage().run(_ctx(tmp_path, 3, record=record))
    assert [c.text for c in out.chunks] == ["text 1", "text 2", "text 3"]
    # 1: the model says yes. 2: no. 3: no line, so the measurements decide (a text-only page gives
    # False).
    assert [c.metadata["view"] for c in out.chunks] == [True, False, False]
    assert out.chunks[0].metadata["chars"] == 6


async def test_blank_page_is_not_marked_but_a_declined_page_is(tmp_path, monkeypatch):
    # Page 2 is blank. Page 3 has text but the model declines it. Of the two pages without text,
    # only page 3 has to be viewed.
    path = tmp_path / "a.pdf"
    c = Canvas(str(path))
    c.drawString(72, 720, "page 1")
    c.showPage()
    c.showPage()
    c.drawString(72, 720, "page 3")
    c.showPage()
    c.save()
    # An empty answer is asked for again (the PDF twice, then a picture). Page 2 gets an empty
    # answer all three times.
    empty = adapters.Reply("", 10, 0)
    replies = iter([adapters.Reply("text 1", 10, 5), empty, empty, empty,
                    adapters.Reply("", 10, 0, refused=True)])

    async def read_page(model, part, prompt, max_tokens):
        return next(replies)

    async def progress(page, result):
        pass

    monkeypatch.setattr(adapters, "read_page", read_page)
    ctx = Context.for_file(path, TranscribeOptions(refusal_limit=0.5), model=MODEL,
                           progress=progress)
    out = await TranscribePage().run(ctx)
    assert [(c.page, c.metadata["view"]) for c in out.chunks] == [(1, False), (2, False), (3, True)]


def test_nothing_replies_become_empty_pages():
    assert _NOTHING.match("No content (images or text) could be read from document 'page.pdf'.")
    assert not _NOTHING.match("# Notice\nNo content may be copied.")
    assert _part_result(1, adapters.Reply("There is no text on this page.", 10, 5)).text == ""
    # Only the frame of an empty table
    assert _part_result(1, adapters.Reply("|  |  |\n| --- | --- |\n|  |  |", 10, 5)).text == ""


def test_all_empty_pages_are_no_text_not_a_failure():
    parts = {1: _part_result(1, adapters.Reply("", 10, 0))}
    out = _chunks(parts, 1, TranscribeOptions(), [])
    assert out.chunks == [] and out.warnings == ["The model found no text on any page"]
