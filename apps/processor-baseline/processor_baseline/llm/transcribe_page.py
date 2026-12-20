"""Reads a PDF page by page: a model writes each page as Markdown. The file is cut into one-page
PDFs and sent one page at a time. No context from earlier pages is passed on.

A page is sent as a one-page PDF, not drawn as a picture. The provider then gives the model both the
text layer and the page picture. Compared with sending a PNG to the same model, this was more
accurate, and cheaper because it used fewer reasoning tokens (about 37% cheaper per page, measured
with gpt-5.6-luna). A picture (PNG) is the fallback:

- If the output hits the cap or is empty, the PDF is sent once more, and after that a picture.
  On a table-of-contents page with thousands of dot leader characters in its text layer, PDF
  input repeated the same character up to the cap, while the picture finished
- If the provider does not take PDFs (NotAccepted), the remaining pages of the job go as
  pictures

After each page, ctx.progress stores the result and usage and checks for cancellation. A
cancellation is therefore noticed at most one page late, and a retry skips the finished pages. A
declined page is kept as an empty result with a warning and the job goes on, but the job fails when
the share of declined pages passes the threshold.
"""

import asyncio
import base64
import dataclasses
import logging
import re
from pathlib import Path
from typing import Literal

from pydantic import Field

from processor_baseline.llm import adapters
from processor_baseline.textcheck import looks_broken
from sergo_processor import page_view, pdf
from sergo_processor.processor import (
    Chunks,
    Context,
    Page,
    PartResult,
    Processor,
    Reject,
    SplitOptions,
    split_pages,
    version_with,
)

log = logging.getLogger(__name__)

# The default prompt. Each prompts/transcribe-N.md is one version: do not edit one, add a new file
# and raise this number. The number is part of the processor version, so the processing history
# shows which prompt read a document.
#   1: the first prompt. It lived in the code and has no file.
#   2: from Appendix A.1 of D-RAC (arXiv:2609.24220, CC BY 4.0), in a variant that writes tables as
#      Markdown tables and not as sentences, and repeats the value of merged cells so every row
#      keeps its context. Changed here: the page annotation rules are gone, because pages go one at
#      a time and each part knows its page, and a rule to keep the original wording was added.
#   3: 2 plus "a page without text gets an empty answer".
#   4: the last line says whether the page has pictures or charts that were not turned into text
#      (visual=yes|no), so an agent views the original of those pages only. The rules for the body
#      are those of 3.
#   5: the prompt's rule 4, which ignored pictures and charts, now asks for a "Figure:" block per
#      chart: title, axes, legend, the values that can be read and the trend, and only what is
#      visible. A page with nothing but a chart gets that block and not an empty answer, and
#      visual=yes still applies when the original is worth viewing. On ViDoRe V3 this raised search
#      hit@10 for 3% more cost.
PROMPT_VERSION = 5
_PROMPT_FILE = Path(__file__).parent / "prompts" / f"transcribe-{PROMPT_VERSION}.md"
PROMPT = _PROMPT_FILE.read_text("utf-8").strip()

# A PDF page whose reply is cut off or empty is sent this many times before a picture is tried
PDF_TRIES = 2

_FENCE = re.compile(r"\A```[a-z]*\n(.*)\n```\Z", re.DOTALL)
# The one line a model writes for an empty page, such as "No content (images or text) could be read
# from …"
_NOTHING = re.compile(
    r"\A\W*(no|there (is|are) no|this page (has|contains) no)\b[^\n]{0,150}\b(content|text)\b"
    r"[^\n]{0,80}\Z", re.IGNORECASE)
# The end of a refusal warning. On a retry, refusals are counted again from the warnings in
# done_parts alone.
DECLINED = "was declined by the model"
# The verdict the model writes on the last line. It stays in the part's text, so it survives a retry
# (done_parts), and is taken off when the chunks are made.
_VISUAL = re.compile(r"\s*<!--\s*sergo:\s*visual\s*=\s*(yes|no)\s*-->\s*$", re.IGNORECASE)


class TranscribeOptions(SplitOptions):
    send_as: Literal["pdf", "png"] = Field(
        "pdf", description="How each page goes to the model — a one-page PDF, or a picture of it")
    # Used when the page goes as a picture. These are D-RAC's rendering settings, and the values
    # that were evaluated.
    dpi: int = Field(200, ge=50, le=300,
                     description="Resolution a page is drawn at when it goes as a picture")
    max_side: int = Field(
        1568, ge=256, le=8192,
        description="Longest side of the picture in pixels — larger pages are scaled down")
    # Generous, because reasoning tokens share the same cap. This is the value that was evaluated.
    max_tokens: int = Field(16000, ge=100, le=32000,
                            description="Output cap per page — bounds the cost")
    refusal_limit: float = Field(
        0.5, ge=0, le=1, description="Fail the job when more than this share of pages is declined")
    prompt: str = Field(PROMPT, description="What the model is asked to do with each page. "
                        "{page} and {total} are filled in")


class TranscribePage(Processor):
    id = "transcribe-page.llm"
    # 2.3: page splitter by default
    version = version_with(f"2.3+prompt{PROMPT_VERSION}", "pypdfium2")
    name = "Model reads each page"
    description = "Sends each PDF page on its own and has a language model write it as Markdown."
    input_formats = ("pdf",)
    options = TranscribeOptions
    uses_model = True
    # Default tokens per page: the last fallback for an estimate. Measured values replace it once
    # there are some. Mean over 667 pages transcribed as one-page PDFs (gpt-5.6-luna, October 2026).
    default_input_tokens_per_page = 3100
    default_output_tokens_per_page = 1200

    async def run(self, ctx: Context) -> Chunks:
        if ctx.model is None:
            raise Reject("No model on this job — approve it with a preset that picks a model")
        opts: TranscribeOptions = ctx.options  # type: ignore[assignment]
        count = await asyncio.to_thread(pdf.page_count, ctx.source)
        reader = _PageReader(ctx, opts, count)
        results: dict[int, PartResult] = dict(ctx.done_parts)
        for n in range(1, count + 1):
            if n in results:
                continue  # a retry: finished pages are not sent again, so not billed twice
            results[n] = await reader.read(n)
            # Stores the result and usage, and stops here if the job was cancelled meanwhile
            await ctx.progress(n, results[n])
        if reader.broken_pages:
            reader.warnings.append(
                f"{len(reader.broken_pages)} of {count} pages had a broken text layer"
                " — read from the page picture")
        profiles = await asyncio.to_thread(pdf.page_profiles, ctx.source)
        return _chunks(results, count, opts, reader.warnings, profiles)


# Asking the model --------------------------------------------------------------------------------

class _PageReader:
    """Has the model read the pages of one job. If the provider does not take PDFs, the remaining
    pages go as pictures: this object carries that state through the job."""

    def __init__(self, ctx: Context, opts: TranscribeOptions, count: int) -> None:
        self.ctx = ctx
        self.opts = opts
        self.count = count
        self.send_pdf = opts.send_as == "pdf"
        self.warnings: list[str] = []  # warnings added once per job
        self.broken_pages: list[int] = []  # pages sent as pictures: broken text layer

    async def read(self, n: int) -> PartResult:
        prompt = self.opts.prompt.replace("{page}", str(n)).replace("{total}", str(self.count))
        # A page with a broken text layer goes as a picture only: given the PDF, the model copies
        # the broken characters
        broken = await asyncio.to_thread(_text_broken, self.ctx.source, n)
        if broken:
            self.broken_pages.append(n)
        reply, sent = await self._ask(n, prompt, as_pdf=self.send_pdf and not broken)
        log.info("page %d/%d (%s): %d in, %d out", n, self.count, sent, reply.input_tokens,
                 reply.output_tokens)
        return _part_result(n, reply)

    async def _ask(self, n: int, prompt: str, as_pdf: bool) -> tuple[adapters.Reply, str]:
        """Returns the reply to keep for page n and the format it was last sent in. A reply that is
        cut off or empty is asked for again: the PDF up to PDF_TRIES times, then a picture. A
        cut-off or empty reply cost money too, so the usage of every try is added up."""
        tried: list[adapters.Reply] = []
        if as_pdf:
            for _ in range(PDF_TRIES):
                reply = await self._ask_with_pdf(n, prompt)
                if reply is None:
                    break
                tried.append(reply)
                if _is_final(reply):
                    return _with_usage_of_all(tried), "pdf"
                _log_not_final(n, "pdf", reply)
        tried.append(await self._ask_with_picture(n, prompt))
        if not _is_final(tried[-1]):
            _log_not_final(n, "png", tried[-1])
        return _with_usage_of_all(tried), "png"

    async def _ask_with_pdf(self, n: int, prompt: str) -> adapters.Reply | None:
        """Sends page n as a one-page PDF. Returns None when the provider does not take PDFs, and
        from then on the job sends pictures."""
        part = adapters.Part("pdf", await asyncio.to_thread(_page_pdf, self.ctx.source, n))
        try:
            return await adapters.read_page(self.ctx.model, part, prompt, self.opts.max_tokens)
        except adapters.NotAccepted as exc:
            log.warning("page %d: %s — sending pictures instead", n, exc)
            self.send_pdf = False
            self.warnings.append(
                f"The model didn't take PDF pages — sent pictures from page {n} on")
            return None

    async def _ask_with_picture(self, n: int, prompt: str) -> adapters.Reply:
        png = await asyncio.to_thread(_page_png, self.ctx.source, n, self.opts.dpi,
                                      self.opts.max_side)
        return await adapters.read_page(self.ctx.model, adapters.Part("png", png), prompt,
                                        self.opts.max_tokens)


def _is_final(reply: adapters.Reply) -> bool:
    """Whether asking again is pointless: the model declined, or the text is there and complete."""
    return reply.refused or bool(reply.text.strip() and not reply.cut)


def _log_not_final(n: int, sent: str, reply: adapters.Reply) -> None:
    log.warning("page %d (%s): %s", n, sent,
                "cut off at the output limit" if reply.cut else "empty")


def _with_usage_of_all(tried: list[adapters.Reply]) -> adapters.Reply:
    """Returns the last reply, carrying the tokens of every try."""
    return dataclasses.replace(tried[-1], input_tokens=sum(r.input_tokens for r in tried),
                               output_tokens=sum(r.output_tokens for r in tried))


def _text_broken(path: Path, n: int) -> bool:
    return looks_broken(pdf.page_text(path, n))


def _page_pdf(path: Path, n: int) -> str:
    """Returns a PDF that holds only page n, as base64."""
    return base64.b64encode(pdf.page_pdf(path, n)).decode()


def _page_png(path: Path, n: int, dpi: int, max_side: int) -> str:
    """Returns page n as a PNG, as base64."""
    return base64.b64encode(pdf.page_png(path, n, dpi, max_side)).decode()


# From replies to chunks --------------------------------------------------------------------------

def _part_result(n: int, reply: adapters.Reply) -> PartResult:
    """Turns one reply into a part. A refusal becomes an empty result with a warning. A reply that
    is still cut off at the cap keeps what arrived, with a warning."""
    warnings = []
    if reply.refused:
        warnings.append(f"Page {n} {DECLINED}")
    elif reply.cut:
        warnings.append(f"Page {n} was cut off at the output limit")
    text, visual = split_visual("" if reply.refused else _unfence(reply.text))
    # Despite the prompt, a model sometimes writes "nothing to read" or copies only the frame of an
    # empty table. That must not become body text.
    if _NOTHING.match(text) or not any(ch.isalnum() for ch in text):
        text = ""
    if visual is not None:
        text = f"{text}\n<!-- sergo: visual={'yes' if visual else 'no'} -->"
    return PartResult(text, reply.input_tokens, reply.output_tokens, warnings, page=n)


def _unfence(text: str) -> str:
    # Despite the prompt, the reply sometimes comes wrapped in a code fence
    text = text.strip()
    m = _FENCE.match(text)
    return m.group(1).strip() if m else text


def split_visual(text: str) -> tuple[str, bool | None]:
    """Returns the body and the model's verdict. The verdict is None when the line is missing (the
    model forgot it). The page measurements decide then."""
    m = _VISUAL.search(text)
    if not m:
        return text, None
    return text[: m.start()].rstrip(), m.group(1).lower() == "yes"


def _chunks(results: dict[int, PartResult], count: int, opts: TranscribeOptions,
            job_warnings: list[str], profiles: list[pdf.PageProfile] | None = None) -> Chunks:
    """Builds the chunks once every page is read. Raises Reject when the declined pages pass the
    threshold, returns no chunks when no page has text, and otherwise cuts the pages into chunks."""
    declined = sum(1 for r in results.values() if any(w.endswith(DECLINED) for w in r.warnings))
    if count and declined / count > opts.refusal_limit:
        raise Reject(f"The model declined {declined} of {count} pages")
    pages = [_page(n, r, profiles) for n, r in sorted(results.items())]
    if not any(p.text.strip() for p in pages):
        # Not a failure: zero chunks ("No text" on screen), the same rule as the parsers
        return Chunks([], job_warnings + ["The model found no text on any page"])
    warnings = job_warnings + [w for r in results.values() for w in r.warnings]
    return Chunks(split_pages(pages, opts, keep_empty=True), warnings)


def _page(n: int, result: PartResult, profiles: list[pdf.PageProfile] | None) -> Page:
    """Returns the Page of one part: its text without the verdict line, and the page metadata.

    Whether a page has to be viewed in the original (metadata.view) is the model's verdict
    (visual=yes|no) when there is one, and is decided from the PDFium measurements otherwise.
    Declined pages and pages without text always get view, except a blank page with nothing drawn on
    it (needs_view)."""
    text, visual = split_visual(result.text)
    profile = profiles[n - 1] if profiles and n - 1 < len(profiles) else pdf.PageProfile(0, 0.0, 0)
    chars = len(text.strip())
    if chars == 0 or visual is None:
        view = page_view.needs_view(chars, profile, text_layer_only=False)
    else:
        view = visual
    return Page(n, text, page_view.page_metadata(chars, profile, view))
