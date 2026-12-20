"""The shape of a Processor: the one class the job.run helper calls (README, "Write a processor").
A helper, so an image may do without it.

job.run reads the class attributes and calls run(). A processor does one of two things. It
reads its `input_formats` and returns Chunks (`read`, for process jobs), or, when it has an
`output_format`, converts the original into that format and returns a File (`convert`, for render
jobs). run() must not block the event loop, because the lease extension runs on the same loop: use
asyncio.to_thread(fn, *args) for sync code and create_subprocess_exec for external programs.

A processor does not decide which files it handles. The API's preset rules do. A processor only
announces what it can do and its defaults.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from importlib.metadata import version as dist_version
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from sergo_processor.registry import Announcement
from sergo_processor.split import Page, Piece, SplitOptions, split_pages


class NoOptions(BaseModel):
    """Options model of a processor that takes none. Rejects any value."""

    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True)
class Document:
    """The columns of a `documents` row that processors read."""

    id: str
    name: str
    content_type: str | None
    original_path: str


@dataclass(frozen=True)
class Model:
    """The model of a job that uses one, copied onto the job at approval. `key` is the sealed
    provider key (open it with sealed.unseal)."""

    id: str
    provider: str
    api: str  # openai | anthropic | gemini
    endpoint: str | None
    name: str
    key: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class PartResult:
    """The result of one part. Recorded through ctx.progress and handed back in done_parts on a
    retry.

    A part is whatever unit the processor works in (page, slide, sheet, section). `page` is the
    page number as the original shows it, or None.
    """

    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    warnings: list[str] = field(default_factory=list)
    page: int | None = None


async def _no_progress(part: int, result: "PartResult") -> None:
    return None


@dataclass(frozen=True)
class Context:
    """What run() receives.

    `source` is the file to read: the original or a rendition for a process job, the original for
    a render job. `ext` is its format. `target` is the format a render job makes, and None for a
    process job.

    A processor that works part by part (model calls) awaits progress(part, result) after each
    part. That records the result, adds the usage, extends the lease and stops the run if the job
    was cancelled meanwhile. On a retry, `done_parts` holds the parts already finished, to be
    skipped. `model` is set only for jobs that use a model.
    """

    document: Document
    source: Path
    ext: str
    options: BaseModel
    workdir: Path
    target: str | None = None
    model: Model | None = None
    done_parts: dict[int, PartResult] = field(default_factory=dict)
    progress: Callable[[int, PartResult], Awaitable[None]] = _no_progress

    @classmethod
    def for_file(cls, path: Path, options: BaseModel | None = None, **fields: Any) -> "Context":
        """A context for running a processor without job.run, in tests and scripts. The document
        is named after the file, `ext` is its extension and `workdir` is `work/` beside it. Pass
        anything else (document, model, progress, done_parts, target) in `fields`."""
        path = Path(path)
        fields.setdefault("ext", path.suffix.removeprefix(".").lower())
        fields.setdefault("workdir", path.parent / "work")
        fields["workdir"].mkdir(parents=True, exist_ok=True)
        document = fields.pop("document", None) or Document(
            "test", path.name, None, f"originals/test/{path.name}")
        return cls(document, path, options=options or NoOptions(), **fields)


@dataclass(frozen=True)
class Chunks:
    """The pieces that become chunks. split_pages() makes them from page texts."""

    chunks: list[Piece]
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class File:
    """The result of a render job. `path` must be inside the workdir. JobHandle.finish_file stores
    it at the rendition key."""

    path: Path
    warnings: list[str] = field(default_factory=list)
    # For formats with pages (pdf). Stored on the rendition row, where estimates read it.
    page_count: int | None = None


Output = Chunks | File


class Reject(Exception):
    """Permanent failure: a damaged file, a password, an unsupported feature. The job fails at
    once.

    `message` is shown on the document screen as is, so write one line a person can act on. Put
    raw material (library exceptions, paths, stderr) in `detail`, which only reaches the log.
    """

    def __init__(self, message: str, detail: str | None = None) -> None:
        super().__init__(message)
        self.detail = detail


class Retry(Exception):
    """Failure worth retrying: an external service, a timeout. Queued again while attempts
    remain."""


class RateLimited(Retry):
    """The provider said to wait (429). Not a failure: the job is claimable again after `after`
    seconds and no attempt is used. With `after` None, it waits the model's retry seconds."""

    def __init__(self, message: str, after: float | None = None) -> None:
        super().__init__(message)
        self.after = after


class Processor:
    """One unit of work. Subclass it, set the four attributes below and implement run().

    The id is `task.method` (read-pdf.pypdfium2) and never contains the image name. How many run
    at once, and where, is decided by the image's main.py.
    """

    id: str
    version: str
    name: str
    input_formats: tuple[str, ...]

    description: str = ""
    # Setting it makes the processor a converter: run() returns a File in this format.
    output_format: str | None = None
    # The options model. Its defaults are the processor's defaults.
    options: type[BaseModel] = NoOptions
    uses_model: bool = False
    # Tokens per page when a model is used: the last fallback for an estimate.
    default_input_tokens_per_page: int | None = None
    default_output_tokens_per_page: int | None = None

    @property
    def kind(self) -> str:
        return "convert" if self.output_format else "read"

    async def run(self, ctx: Context) -> Output:
        raise NotImplementedError

    def announcement(self) -> Announcement:
        """What the processor announces to the registry. The options model becomes a JSON
        Schema."""
        return Announcement(
            id=self.id,
            version=self.version,
            kind=self.kind,
            name=self.name,
            description=self.description,
            input_formats=list(self.input_formats),
            output_format=self.output_format,
            options_schema=self.options.model_json_schema(),
            uses_model=self.uses_model,
            default_input_tokens_per_page=self.default_input_tokens_per_page,
            default_output_tokens_per_page=self.default_output_tokens_per_page,
        )


def version_with(own: str, *dists: str) -> str:
    """Appends the installed version of the libraries a processor relies on:
    version_with("1.1", "python-docx") gives "1.1+python-docx1.2.0". A name that ends in a digit
    gets a hyphen (pypdfium2-5.14.0). A library upgrade can change the output, so the processing
    history records it. `own` may carry more than a number, such as a prompt revision."""
    return "+".join([own, *(f"{d}{'-' if d[-1].isdigit() else ''}{dist_version(d)}" for d in dists)])


__all__ = [
    "Chunks",
    "Context",
    "Document",
    "File",
    "Model",
    "NoOptions",
    "Output",
    "Page",
    "PartResult",
    "Piece",
    "Processor",
    "RateLimited",
    "Reject",
    "Retry",
    "SplitOptions",
    "split_pages",
    "version_with",
]
