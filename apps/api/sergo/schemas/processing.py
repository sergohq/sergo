"""Starting processing: the presets and models a person picks from, what measuring found, and what a
batch started.
"""

from typing import Any, Literal

from pydantic import Field

from .base import Model, ProcessingStatus, Ref


class ProcessTarget(Model):
    """One row of the processing dialog. When a folder is picked, the server expands it."""

    id: str
    name: str
    format: str | None  # the extension, None when unknown
    size_bytes: int | None
    # The processing status now. A queued or running document cannot be approved again.
    status: ProcessingStatus


class ProcessResult(Model):
    """The result of processing.

    A dry run gives the rows after expanding folders, with their status now. Otherwise it gives
    the rows that were submitted, with their status afterwards.
    """

    count: int
    documents: list[ProcessTarget]


class MeasurementList(Model):
    items: list["Measurement"]


class Measurement(Model):
    """One row of what an AI estimate is built from.

    While it is queued or running (the rendition is being made), the processing dialog asks
    again.
    """

    id: str
    status: Literal["queued", "running", "done", "failed"]
    page_count: int | None
    reason: str | None


class Rule(Model):
    """One group of preset rules: the formats that share a format to read and a processor."""

    formats: list[str] = Field(description="File types, such as `docx`")
    # None: the original. Otherwise the rendition in that format.
    read_as: str | None = Field(description="`pdf` when it reads the PDF copy, null when it reads the original")
    processor: Ref
    # Rows of this group go through model, measurement, estimate and credits.
    uses_model: bool = Field(description="A language model reads these files, for credits")
    # Only the values laid over the processor's defaults. An admin's options for one file go on
    # top of these.
    options: dict[str, Any] = Field(description="Options set on top of the processor's defaults")
    # The processor has never announced itself: processing waits until it does.
    missing: bool = Field(description="The processor has never started — files wait until it does")
    # No live instance serves the processor: processing waits for one.
    not_running: bool = Field(description="The processor is not running now — files wait until it is")


class Preset(Model):
    """One preset that can be used.

    Read by the processing dialog, and by API callers choosing a preset_id for an upload.
    """

    id: str = Field(description="What to send as `preset_id`, such as `basic`")
    name: str
    description: str
    # admins: shown only to admins (to try a new preset out of sight). all: everyone.
    availability: Literal["admins", "all"] = Field(description="`admins` when only admins can use it")
    uses_model: bool = Field(description="Some file types are read by a language model, for credits")
    rules: list[Rule] = Field(description="What it does with each file type")


class PresetList(Model):
    items: list[Preset]
    # What the person last processed with. None when it cannot be used now.
    last_used_id: str | None = Field(description="The preset this person used last, if it is still available")


class ModelEstimate(Model):
    """Tokens per page for (this model, one processor).

    The same values the server uses when it reserves credits.
    """

    processor_id: str
    input_tokens_per_page: int
    output_tokens_per_page: int
    # Where the values come from: observed (the average of recent pages), set by an admin, or
    # the processor's default.
    source: Literal["observed", "manual", "default", "none"] = Field(
        "none", description="`observed`: the average of pages read lately. `manual`: set by an admin. "
                            "`default`: the processor's default")
    # Pages the observed average could draw on (at most 200). Under 20, it is not used.
    sample_count: int = Field(0, description="Pages read so far that the average could use")


class AiModel(Model):
    """One model that can be used. Prices are per 1M tokens, in the display unit."""

    id: str = Field(description="What to send as `model_id`")
    name: str
    provider: Ref
    external: bool = Field(description="Pages are sent to a provider outside this install")
    vision: bool = Field(description="It can read page pictures")
    input_price: float = Field(description="Credits per million input tokens")
    output_price: float = Field(description="Credits per million output tokens")
    # One for each processor that uses a model among the rules of the usable presets.
    estimates: list[ModelEstimate] = Field(description="Tokens per page it is expected to use, for each "
                                                       "processor that calls a model")


class AiModelList(Model):
    items: list[AiModel]
    # What to preselect when there is no last choice.
    default_id: str | None = Field(description="The model an admin made the default")
    last_used_id: str | None = Field(description="The model this person used last")
