"""The shared part of the settings models: deep-merges given values over defaults and validates.

Defaults live only in each backend's settings models (backends/<backend>/config.py). The values
given when a definition is created are merged over the defaults and the whole result is stored,
so the stored JSON is everything that is actually in effect. A fingerprint is computed from the
stored value read with the current model and dumped again. Code reads settings as attributes and
never handles a missing key.

What happens when a model changes:

- Changing only the default of an existing field is safe. Existing definitions use their stored
  value
- Adding a field fills the default into old rows too, which changes their fingerprint. In
  index_config, every existing definition then needs a rebuild (and until it runs, Postgres
  reads the new store). In query_defaults, only settings_fp changes
- Removing or renaming a field makes old rows unreadable, so ship an UPDATE that fixes the rows
  together with the change
"""

from typing import Any, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from sergo_search.errors import ConfigError
from sergo_search.tables import IDENTIFIER_PATTERN

M = TypeVar("M", bound=BaseModel)


class Model(BaseModel):
    """Base model that rejects unknown keys, so a typo is not silently replaced by a default."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class Signal(Model):
    """Query settings of one signal.

    A weight of 0 turns the signal off. Its results would be dropped when signals are combined,
    so its query is not run at all.
    """

    # Relative: only the ratio between the active signals matters
    weight: float = Field(0.0, ge=0)
    # Candidates taken per signal. Below top_k, a query can return fewer than top_k results
    fetch: int = Field(30, ge=1)

    @property
    def active(self) -> bool:
        return self.weight > 0


class Unimplemented(Signal):
    """Placeholder signal. Turning it on is rejected, so it never silently returns nothing."""

    @model_validator(mode="after")
    def _off(self) -> "Unimplemented":
        if self.active:
            raise ValueError("this signal is not implemented yet; keep weight at 0")
        return self


class Rerank(Model):
    """Settings for rescoring the top candidates of the combined signals with a reranker.

    This is not a signal. It runs after the signals are combined, and it replaces the score with
    the reranker's score: the two are not blended. A reranker of None turns it off.
    """

    # rerankers.id. A name, not an FK, so that a query's overrides can change it or turn it off
    reranker: str | None = Field(None, pattern=IDENTIFIER_PATTERN)
    # Candidates to rescore. No more than this many results come back, so below top_k a query
    # returns fewer than top_k results
    candidates: int = Field(30, ge=1)
    # The document passed to the reranker. title_text is title + newline + text, or the text
    # alone when there is no title
    input: Literal["title_text", "text"] = "title_text"

    @property
    def active(self) -> bool:
        return self.reranker is not None


def merge(base: dict, overrides: dict) -> dict:
    """Deep-merges overrides over base: two dicts are merged key by key, anything else replaces.

    A dict with a different "type" replaces the old one whole. Switching the OpenSearch lexical
    settings from english to nori must not leave the english keys behind.
    """
    out = dict(base)
    for key, value in overrides.items():
        old = out.get(key)
        same_type = (
            isinstance(old, dict)
            and isinstance(value, dict)
            and (value.get("type", old.get("type")) == old.get("type"))
        )
        out[key] = merge(old, value) if same_type else value
    return out


def _message(e: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(p) for p in err['loc']) or '(root)'}: {err['msg']}" for err in e.errors()
    )


# Context key that tells validators to do the work done only when a definition is created
# (filling in the analyzer settings)
FILL = "fill"


def build(cls: type[M], overrides: dict | None, what: str) -> M:
    """Returns the validated model for a new definition: overrides merged over the defaults.

    Raises ConfigError naming the key path on failure.
    """
    if overrides is not None and not isinstance(overrides, dict):
        raise ConfigError(f"{what}: expected an object")
    base = cls().model_dump(mode="json")
    return _validate(cls, merge(base, overrides or {}), what, {FILL: True})


def parse(cls: type[M], data: Any, what: str) -> M:
    """Reads stored JSON into the model. A row edited by hand is validated here too.

    Analyzer settings are only checked by name, so that the analyzer module is not imported.
    Their keys and version are checked on use (analyzers.tokenize).
    """
    if not isinstance(data, dict):
        raise ConfigError(f"{what}: expected an object")
    return _validate(cls, data, what, {})


def _validate(cls: type[M], data: dict, what: str, context: dict) -> M:
    try:
        return cls.model_validate(data, context=context)
    except ValidationError as e:
        raise ConfigError(f"{what}: {_message(e)}") from None


def dump(model: BaseModel) -> dict:
    """Returns the JSON form of a model, the one used for storage, fingerprints and RUN.json."""
    return model.model_dump(mode="json")
