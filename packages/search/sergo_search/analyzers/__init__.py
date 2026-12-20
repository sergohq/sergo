"""Morphological analyzers that run in the app, outside the engine.

An analyzer splits text and returns the morphemes to keep, joined by spaces. It is used when the
engine has no usable analyzer of its own: Postgres, for example, has no Korean parser. Each
analyzer is one module that defines these names.

    VERSION                           version of the installed implementation
    DEFAULTS                          defaults for a new config. config() fills name and version
    tokenize(cfg, texts) -> [str | dict]
                                      tokens to keep for each text. Synchronous and CPU-bound

Tokens come in two kinds (KINDS). main tokens are certain, and aux tokens are uncertain
candidates (such as the bi-grams of an unknown word). An analyzer returns one string (all main)
or a {"main", "aux"} dict. Backends give aux a lower weight.

A config has the shape `{"name", "version", <analyzer-specific keys>}` and is stored in the
index_config of an index definition. A query must be split with the same analyzer and version as
the documents, or the tokens do not match. So a config whose version differs from the installed
one raises an error, which is better than silently producing different tokens. Modules are
imported on first use, because each analyzer has heavy dependencies and a slow model load.
"""

import asyncio
import importlib
from types import ModuleType

from sergo_search.errors import AnalyzerMismatch, ConfigError

ANALYZERS = ("kiwi",)

KINDS = ("main", "aux")


def module(name: str) -> ModuleType:
    """Imports the module of the analyzer and returns it."""
    if name not in ANALYZERS:
        raise ConfigError(f"unknown analyzer {name!r}; known: {', '.join(ANALYZERS)}")
    try:
        return importlib.import_module(f"sergo_search.analyzers.{name}")
    except ImportError as e:
        # The extra is not installed (PackageNotFoundError is an ImportError too). Report what
        # is missing instead of a traceback
        raise ConfigError(f"analyzer {name} is not available: {e}") from e


def config(name: str, **overrides) -> dict:
    """Builds the config dict of the analyzer for a new definition.

    overrides go on top of the installed version and the analyzer's defaults.
    """
    m = module(name)
    cfg = {"name": name, "version": m.VERSION, **m.DEFAULTS, **overrides}
    validate(cfg)
    return cfg


def validate(cfg: dict) -> None:
    """Checks that the keys are exactly the keys of that analyzer.

    This keeps a typo from being silently hidden by a default. The version is checked at use.
    """
    m = module(cfg.get("name", ""))
    allowed = {"name", "version", *m.DEFAULTS}
    unknown = set(cfg) - allowed
    if unknown:
        raise ConfigError(f"analyzer {cfg['name']}: unknown keys {', '.join(sorted(unknown))}")
    missing = allowed - set(cfg)
    if missing:
        raise ConfigError(f"analyzer {cfg['name']}: missing keys {', '.join(sorted(missing))}")


def _module_for(cfg: dict) -> ModuleType:
    """Returns the module of the analyzer that cfg names, after checking that cfg fits it.

    Reading a stored row looks only at the name, without importing the module, so the keys and
    the version are checked here, at use time.
    """
    m = module(cfg.get("name", ""))
    validate(cfg)
    if cfg.get("version") != m.VERSION:
        raise AnalyzerMismatch(
            f"analyzer {cfg['name']} expects version {cfg.get('version')}, installed {m.VERSION}"
        )
    return m


def _by_kind(tokens: str | dict) -> dict[str, str]:
    """Returns the token string of each kind. A plain string is all main."""
    if isinstance(tokens, str):
        return {"main": tokens, "aux": ""}
    return {kind: tokens.get(kind, "") for kind in KINDS}


async def tokenize(cfg: dict, texts: list[str]) -> list[dict[str, str]]:
    """Returns the token string of each kind for each text.

    Runs in a thread, because tokenizing is CPU-bound and would block the event loop.
    """
    m = _module_for(cfg)
    per_text = await asyncio.to_thread(m.tokenize, cfg, texts)
    return [_by_kind(tokens) for tokens in per_text]


def query_text(tokens: dict[str, str]) -> str:
    """Joins the query tokens of every kind.

    The weight comes from the kind of the token on the document side.
    """
    return " ".join(tokens[kind] for kind in KINDS if tokens[kind])
