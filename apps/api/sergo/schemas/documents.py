"""Documents: the document itself with its derived status, its processing history, its chunks and
renditions.
"""

from typing import Any, Literal

from pydantic import ConfigDict, Field

from .base import Model, PersonRef, ProcessingStatus, Ref


class Processing(Model):
    """The processing status of a document.

    It is not stored: it is computed on read from the latest processor_jobs row.

    status: none (no process job other than cancelled or removed ones: Not processed), queued
    (approved, waiting to start), running, done or failed. A document is being processed, and
    cannot be approved again, while it is queued or running.
    When queued, waiting_for says what it waits for: conversion (the PDF rendition), turn (its
    turn: the model's concurrency limit, or the processor is down) or retry (after a failure or
    a 429, at retry_at; error has the reason).
    """

    status: ProcessingStatus = Field(description="`none` (never processed: Not processed), `queued`, `running`, "
                                               "`done` or `failed`")
    waiting_for: Literal["conversion", "turn", "retry"] | None = Field(
        None, description="When queued, what it waits for: its PDF copy, its turn, or the time to try again")
    # It is waiting or running, but no processor that could take it is up (the converter, when it
    # waits for conversion). It carries on when one starts.
    stalled: bool = Field(False, description="No processor for this is running — it carries on when one starts")
    retry_at: str | None = Field(None, description="When it tries again, after a failure that may pass")
    # The preset and processor of that job. name is None when the preset was deleted.
    preset: Ref | None = Field(None, description="The preset of the latest processing")
    processor: Ref | None = Field(None, description="The processor that read the file")
    error: str | None = Field(None, description="Why it failed, or why it is trying again")
    warnings: list[str] = Field(default_factory=list, description="Things to know, such as pages with no text")
    # When the status last changed: the latest of finished, started and created.
    changed_at: str | None = Field(None, description="When the status last changed")
    # What that job read: None is the original, otherwise the rendition in that format (the PDF
    # of an Office file). The pages on the chunks are the pages of that file.
    rendition_format: str | None = Field(None, description="`pdf` when it read the PDF copy of an Office file, "
                                                           "null when it read the original")
    # Pages finished so far while running, only for processors that read page by page (models).
    # The total is Document.page_count.
    done_page_count: int | None = Field(None, description="While a model reads page by page, how many pages it "
                                                          "has read")


class DeferredApproval(Model):
    """The pending approval of a file uploaded with an API key.

    measuring: waiting to be measured. rejected: with the reason, such as an estimate over
    max_credits.
    """

    status: Literal["measuring", "rejected"] = Field(
        description="`measuring`: waiting for a page count before it starts. `rejected`: it was not processed")
    reason: str | None = Field(description="Why it was not processed, such as an estimate over `max_credits`")
    estimate: float | None = Field(description="The estimated cost, once the pages are counted")


# Example for the public HTTP API reference: a processed document that shows up in search.
DOCUMENT_EXAMPLE = {
    "id": "4kTq8Wmz", "name": "Leave policy.pdf", "folder_id": "Hn3pX7cR", "format": "pdf",
    "size_bytes": 482113, "page_count": 12, "pages_estimated": False, "chunk_count": 14, "indexed": True,
    "pages_to_view": [5],
    "processing": {
        "status": "done", "waiting_for": None, "stalled": False, "retry_at": None,
        "preset": {"id": "basic", "name": "Basic"},
        "processor": {"id": "read-pdf.pypdfium2", "name": "PDF text layer"},
        "error": None, "warnings": [], "changed_at": "2026-11-02T09:14:03+00:00",
        "rendition_format": None, "done_page_count": None,
    },
    "deferred_approval": None, "shared_with": [],
    "uploaded_by": {"username": "ava-hr", "name": "Ava Bennett"},
    "uploaded_at": "2026-11-02T09:13:51+00:00",
}


class Document(Model):
    model_config = ConfigDict(json_schema_extra={"examples": [DOCUMENT_EXAMPLE]})

    id: str
    name: str = Field(description="The file name, with its extension")
    folder_id: str = Field(description="The folder it is in")
    # The format processing sees, from the extension and content type. None when unknown.
    format: str | None = Field(None, description="The file type processing sees, such as `pdf` or `docx`")
    size_bytes: int | None = Field(None, description="The size of the original")
    # Pages of the PDF (the original or the rendition). Without one, the page count the chunks
    # give, which is an estimate for a format without pages.
    page_count: int | None = Field(None, description="Pages of the PDF, or of the PDF copy of an Office file")
    # The pages on the chunks are estimates, for a format without pages (docx, txt). False once
    # they are matched to the PDF copy.
    pages_estimated: bool = Field(False, description="The page numbers are estimates, for a file without pages "
                                                     "of its own")
    # Chunks that have text. The empty chunks of pages without text are not counted.
    chunk_count: int = Field(description="How many chunks of text processing made")
    indexed: bool = Field(description="All its chunks are in the search index")
    # Pages where the text is not enough and the original has to be looked at.
    pages_to_view: list[int] = Field([], description="Pages whose text may miss a figure, chart or table — "
                                                     "worth looking at as a picture")
    processing: Processing
    deferred_approval: DeferredApproval | None = Field(
        None, description="For a file uploaded with `preset_id` that a model reads: whether it started")
    # People this document was shared with as a single file. Managers inherited from the folder
    # are in /documents/{id}/managers.
    shared_with: list[PersonRef] = Field([], description="People this file was shared with on its own")
    uploaded_by: PersonRef
    uploaded_at: str


class DocumentList(Model):
    items: list[Document]


class ProcessingJob(Model):
    """One processor_jobs row, an entry in a document's processing history.

    The latest process job that was not cancelled is the current status.

    kind: render (makes the rendition in rendition_format) or process (makes chunks, reading the
    rendition in rendition_format or the original).
    options is every value actually used, and processor_version the version of the processor
    that ran it (filled in when the job ends).
    """

    id: int
    kind: Literal["render", "process"]
    processor: Ref | None
    processor_version: str | None
    preset: Ref | None  # process jobs only
    rendition_format: str | None
    options: dict[str, Any] | None
    # Jobs that used a model only: the model picked at approval, with its current name (the name
    # sent to the provider, if it was deleted).
    model: Ref | None = None
    # Names of the options that differ from the processor's defaults. None when they cannot be
    # compared: the version that ran the job differs from the processor now.
    changed_options: list[str] | None = None
    # removed: the result of a finished run was taken out of search (Remove from search).
    status: Literal["waiting", "queued", "running", "done", "failed", "cancelled", "removed"]
    attempts: int
    # Jobs paid with credits only: the reserved estimate, and usage so far × the price charged
    # (a running total until settled). In the display unit.
    estimate: float | None = None
    cost: float | None = None
    settled: bool = False
    error: str | None
    warnings: list[str]
    created_at: str
    started_at: str | None
    finished_at: str | None


class JobList(Model):
    items: list[ProcessingJob]


class ChunkItem(Model):
    seq: int = Field(description="Its place in the document, from 0")
    page: int | None = Field(description="The page it starts on")
    char_count: int
    text: str = Field(description="The text, in Markdown")
    # The section heading of a docx, the slide title of a pptx.
    heading: str | None = Field(None, description="The heading of its section in Word files, or "
                                                  "the slide title in PowerPoint files")


class Chunks(Model):
    page: int = Field(description="The page these chunks start on")
    page_count: int
    chunk_count: int = Field(description="Chunks in the whole document")
    offset: int = Field(description="Chunks before this page")
    pages_to_view: list[int] = Field([], description="Pages whose text may miss a figure, chart or table")
    pages_estimated: bool = Field(False, description="The page numbers are estimates")
    items: list[ChunkItem]


class Rendition(Model):
    """The state of one rendition, for when the document screen shows a PDF, not the original."""
    status: ProcessingStatus = Field(description="`done` when the copy is ready; `none` when there is none")
    reason: str | None = Field(None, description="Why there is no copy, when it failed")
    page_count: int | None = None
