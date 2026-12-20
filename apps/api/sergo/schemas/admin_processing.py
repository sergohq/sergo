"""Admin › Processing: processors and their queue, presets and their rules, language models and
their providers.
"""

from typing import Any, Literal

from pydantic import Field

from .base import Model, PersonRef, Ref


class Processor(Model):
    """A processor announced by a container. Code fills every field.

    A read processor reads input_formats into chunks; a convert processor turns them into
    output_format.
    """

    id: str
    version: str
    kind: Literal["read", "convert"]
    name: str
    description: str
    input_formats: list[str]
    output_format: str | None
    options_schema: dict[str, Any]  # JSON Schema of the options, defaults included
    uses_model: bool
    default_input_tokens_per_page: int | None  # default tokens per page, when it uses a model
    default_output_tokens_per_page: int | None
    alive: bool  # whether an instance serving it has a recent heartbeat
    last_seen_at: str | None  # the latest heartbeat, None when no instance serves it
    image: str | None  # the image that announced it last: what to start when it is down


class ProcessorInstance(Model):
    id: str  # hostname:pid
    image: str
    processor_ids: list[str]
    slots: int
    running_count: int  # jobs it holds now
    alive: bool
    started_at: str
    last_seen_at: str


class RunningJob(Model):
    id: int
    processor_id: str | None
    document: Ref  # its name is None when the document was deleted
    attempts: int
    claimed_by: str | None
    started_at: str | None
    lease_expired: bool  # the holder may be dead; the next poll reclaims the job


class FailedJob(Model):
    """One recent failure. Metadata only.

    A failure is left out once a later job for the same work was submitted.
    """
    id: int
    processor_id: str | None
    kind: Literal["process", "render"]
    rendition_format: str | None
    document: Ref  # its name is None when the document was deleted
    folder_id: str | None  # None when the document was deleted or is in Trash
    uploaded_by: PersonRef | None
    failed_at: str | None
    error: str


class JobQueue(Model):
    """The processing queue.

    Counts per processor and status (processor_id → status → count), the running jobs, and the
    20 latest failures.
    """

    counts: dict[str, dict[str, int]]
    running: list[RunningJob]
    failures: list[FailedJob]


class ProcessorList(Model):
    processors: list[Processor]
    instances: list[ProcessorInstance]
    queue: JobQueue


class DefaultRule(Model):
    """A rule the install suggests.

    Shown next to a changed rule, or listed among the formats an admin took out (dropped).
    """

    formats: list[str] = Field(default_factory=list)
    read_as: str | None
    processor: Ref
    options: dict[str, Any]


class PresetRule(Model):
    """One group of preset rules: the formats that share the same processing.

    The same processing means the same format to read, processor and options. Rules are stored
    as one row per format.
    """

    formats: list[str]
    # None: the original. Otherwise the rendition in that format (the system picks the converter).
    read_as: str | None
    processor: Ref
    uses_model: bool  # rows of this group go through model, measurement, estimate and credits
    options: dict[str, Any]  # only the values laid over the processor's defaults
    missing: bool  # the processor has never announced itself: processing waits until it does
    not_running: bool  # no live instance serves the processor: processing waits for one
    # default: as the install suggests. changed: an admin edited it. custom: in a preset an
    # admin made.
    source: Literal["default", "changed", "custom"] = "custom"
    default: DefaultRule | None = None  # for a changed rule, the rule the install suggests


class AdminPreset(Model):
    id: str
    name: str
    description: str
    position: int
    # off: nobody can use it. admins: only admins see it and approve with it. all: everyone.
    availability: Literal["off", "admins", "all"]
    uses_model: bool  # whether any rule uses a model: how the dialog tells free presets
    rules: list[PresetRule]
    # A preset the install suggests. Only its changes are in the DB, and "Use the default"
    # reverts them.
    builtin: bool = False
    # A suggested preset that an admin deleted. Only the admin screen shows it, and restore
    # brings it back.
    removed: bool = False
    # Fields that differ from the default (name, availability …).
    changed: list[str] = Field(default_factory=list)
    # Formats the install suggests that an admin took out.
    dropped: list[DefaultRule] = Field(default_factory=list)


class AdminPresetList(Model):
    items: list[AdminPreset]


class TokenCounts(Model):
    input_tokens_per_page: int
    output_tokens_per_page: int


class ObservedTokens(TokenCounts):
    sample_count: int


class TokenEstimate(Model):
    """Tokens per page for one (model, processor).

    Estimates use `used`, which is the observed value, else the manual one, else the default.
    """

    model: Ref
    processor: Ref
    observed: ObservedTokens | None  # when there are samples; used only from min_sample_count on
    manual: TokenCounts | None
    default: TokenCounts | None
    used: TokenCounts
    source: Literal["observed", "manual", "default", "none"]
    min_sample_count: int


class TokenEstimateList(Model):
    items: list[TokenEstimate]


ProviderKind = Literal["openai", "anthropic", "gemini", "openai-compatible", "cohere", "tei"]
# What a model is used for. It belongs to the registered model, not to the provider.
ModelUse = Literal["language", "embedding", "rerank"]


class AdminModel(Model):
    id: str
    name: str
    provider_model: str  # the provider's name for the model
    provider: Ref
    external: bool  # whether document content goes to a provider outside the install
    input_cost: float  # cost per 1M tokens, in the display unit
    output_cost: float
    margin_percent: int | None  # None: the install's margin_percent
    input_price: float  # the price charged (cost + margin); estimates use it
    output_price: float
    max_concurrency: int
    retry_seconds: int
    vision: bool
    enabled: bool
    is_default: bool  # preselected in the dialog when there is no last choice; at most one


class AdminModelList(Model):
    items: list[AdminModel]


class UsedFor(Model):
    """How many models are registered with the provider, per use.

    A provider has no use of its own, so it is shown by what its models are used for.
    """

    language: int
    embedding: int
    rerank: int


class ModelProvider(Model):
    id: str
    name: str
    kind: ProviderKind
    endpoint: str | None
    external: bool
    # The sealed key, masked (first and last four). The key itself is never shown again.
    masked: str | None
    used_for: UsedFor


class ProviderKindInfo(Model):
    """One kind of provider: what it can do and which fields it takes (ai_models.KINDS)."""

    kind: ProviderKind
    name: str  # the default when the name is left empty
    uses: list[ModelUse]
    key_required: bool
    endpoint: Literal["none", "optional", "required"]


class ModelProviderList(Model):
    items: list[ModelProvider]
    kinds: list[ProviderKindInfo]  # the provider kinds to pick from


class AvailableModels(Model):
    """The model names the provider lists for its key right now.

    The list to pick from when registering a model.
    """

    items: list[str]
