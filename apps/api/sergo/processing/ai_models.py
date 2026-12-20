"""AI models and their providers: picking the model an approval carries, and listing models.

A provider is one of KINDS. The kind decides what the provider can do (language model, embedding,
rerank) and how it is called. A provider row stores no use, because one connection can serve
several uses. Prices are stored as cost, and the billed price adds the margin (credits.charge).
"""

import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_processor import queue

from ..core.db import model_providers, models
from ..core.errors import ApiError
from . import credits

USES = ("language", "embedding", "rerank")
OPENAI_BASE = "https://api.openai.com/v1"
COHERE_BASE = "https://api.cohere.com/v2"


@dataclass(frozen=True)
class Kind:
    """One kind of provider. It decides the fields of the admin form and how the API is called."""

    name: str  # default name when the admin leaves it blank
    uses: tuple[str, ...]  # which of USES it can serve
    key_required: bool
    # Whether it takes an endpoint, and whether one is required. Only kinds that take one can be
    # marked as inside the install (external=false)
    endpoint: str  # none | optional | required
    adapter: str | None = None  # language model adapter: `model_api` on the job row
    embedder: str | None = None  # `embedders.api` in sergo_search
    reranker: str | None = None  # `rerankers.api` in sergo_search
    base: str | None = None  # where embedding and rerank calls go when no endpoint is set


KINDS = {
    "openai": Kind("OpenAI", ("language", "embedding"), True, "none", "openai", "openai",
                   base=OPENAI_BASE),
    "anthropic": Kind("Claude", ("language",), True, "none", "anthropic"),
    # Embedding probably works through Gemini's OpenAI-compatible endpoint, but that is untested
    "gemini": Kind("Gemini", ("language",), True, "none", "gemini"),
    # Self-hosted servers often run without a key. vLLM serves chat, embeddings and a
    # Cohere-style /rerank together
    "openai-compatible": Kind("Custom", USES, False, "required", "openai", "openai", "cohere"),
    # /rerank in the style of Cohere, Jina and Voyage. With no endpoint it calls Cohere
    "cohere": Kind("Cohere", ("rerank",), True, "optional", reranker="cohere", base=COHERE_BASE),
    # One server serves one model, and /info says whether it is an embedder or a reranker
    "tei": Kind("TEI", ("embedding", "rerank"), False, "required", embedder="tei", reranker="tei"),
}


def adapter(kind: str) -> str:
    """Returns the adapter of a provider kind (openai, anthropic, gemini): the job's `model_api`."""
    a = KINDS[kind].adapter
    if a is None:
        raise ValueError(f"{kind} providers don't serve language models")
    return a


def search_endpoint(kind: str, endpoint: str | None) -> str:
    """Returns where embedding and rerank calls go: the provider's endpoint or its kind's base."""
    found = endpoint or KINDS[kind].base
    if not found:
        raise ValueError(f"{kind} providers need an endpoint")
    return found


async def model_choice(conn: AsyncConnection, model_id: str) -> queue.ModelChoice | None:
    """Returns the model an approval carries, or None unless it is enabled and takes images.

    Processors that use a model send it pages as images.
    """
    row = (await conn.execute(
        select(models, model_providers.c.kind, model_providers.c.endpoint, model_providers.c.api_key)
        .select_from(models.join(model_providers, model_providers.c.id == models.c.provider_id))
        .where(models.c.id == model_id, models.c.enabled, models.c.vision)
    )).mappings().first()
    if row is None:
        return None
    # The key goes onto the job still sealed. The processor that calls the model opens it
    return queue.ModelChoice(row["id"], row["provider_id"], adapter(row["kind"]), row["endpoint"],
                             row["provider_model"], row["max_concurrency"], row["retry_seconds"], row["api_key"])


async def model_list(conn: AsyncConnection, *, enabled_only: bool = False) -> list[dict]:
    """Lists models with their providers, for the processing dialog and the admin screen.

    Prices are in display units (stored in micro units). `input_cost` is the cost and `input_price`
    is the billed price with the margin added. Estimates use the price.
    """
    q = (select(models, model_providers.c.name.label("provider_name"), model_providers.c.external)
         .select_from(models.join(model_providers, model_providers.c.id == models.c.provider_id))
         .order_by(models.c.name))
    if enabled_only:
        q = q.where(models.c.enabled, models.c.vision)
    out = []
    for r in (await conn.execute(q)).mappings():
        prices = await credits.prices(conn, r["id"])
        out.append({
            "id": r["id"], "provider_id": r["provider_id"], "provider_name": r["provider_name"],
            "external": r["external"], "name": r["name"], "provider_model": r["provider_model"],
            "input_cost": r["input_cost"] / credits.MICRO, "output_cost": r["output_cost"] / credits.MICRO,
            "margin_percent": r["margin_percent"],
            "input_price": prices.input_price / credits.MICRO,
            "output_price": prices.output_price / credits.MICRO,
            "vision": r["vision"], "enabled": r["enabled"], "max_concurrency": r["max_concurrency"],
            "retry_seconds": r["retry_seconds"], "is_default": r["is_default"],
        })
    return out


def invalid_model(message: str) -> ApiError:
    return ApiError(422, "invalid_model", message)


async def free_id(conn, column, raw: str, fallback: str) -> str:
    """Makes an id from `raw`, with -2, -3 … appended when taken. For providers and models."""
    base = re.sub(r"[^a-z0-9._-]+", "-", raw.lower()).strip("-._") or fallback
    taken = set((await conn.execute(select(column).where(column.like(f"{base}%")))).scalars())
    n = 1
    while (new := base if n == 1 else f"{base}-{n}") in taken:
        n += 1
    return new
