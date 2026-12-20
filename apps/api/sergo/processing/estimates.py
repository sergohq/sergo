"""The numbers behind estimates: tokens per page for a (model, processor) pair.

The order is observed, then manual, then the processor's default. Observed is the average of the
real tokens kept in `processor_job_parts`, so it corrects itself as the install is used. Input
tokens depend on the model (how it counts images) and the resolution, and output tokens on the
task, which is why the key is model × processor.
"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_processor import queue

from ..core.db import processing_estimates, processors

# Window and threshold for observed values: look at this many recent parts, and do not use the
# average when there are fewer than MIN_SAMPLES
WINDOW = 200
MIN_SAMPLES = 20

T = processing_estimates.c


@dataclass(frozen=True)
class PerPage:
    input: int
    output: int
    source: str  # observed · manual · default · none
    samples: int = 0  # parts available for observing, counted even when below the threshold


async def observed(conn: AsyncConnection, model_id: str, processor_id: str) -> tuple[int, int, int]:
    """Returns (average input, average output, sample count) over the most recent WINDOW parts."""
    return await queue.recent_part_tokens(conn, model_id, processor_id, WINDOW)


async def manual(conn: AsyncConnection, model_id: str, processor_id: str) -> tuple[int, int] | None:
    row = (await conn.execute(
        select(T.input_tokens_per_page, T.output_tokens_per_page)
        .where(T.model_id == model_id, T.processor_id == processor_id))).first()
    return (row.input_tokens_per_page, row.output_tokens_per_page) if row else None


async def default(conn: AsyncConnection, processor_id: str) -> tuple[int, int] | None:
    row = (await conn.execute(
        select(processors.c.default_input_tokens_per_page, processors.c.default_output_tokens_per_page)
        .where(processors.c.id == processor_id))).first()
    if row is None or row.default_input_tokens_per_page is None:
        return None
    return row.default_input_tokens_per_page, row.default_output_tokens_per_page or 0


def choose(seen: tuple[int, int, int], manual: tuple[int, int] | None,
           default: tuple[int, int] | None) -> PerPage:
    """Picks the value for an estimate.

    Observed when it has enough samples, else manual, else the processor's default, else 0.
    """
    i, o, n = seen
    if n >= MIN_SAMPLES:
        return PerPage(i, o, "observed", n)
    if manual:
        return PerPage(*manual, "manual", n)
    if default:
        return PerPage(*default, "default", n)
    return PerPage(0, 0, "none", n)


async def per_page(conn: AsyncConnection, model_id: str, processor_id: str) -> PerPage:
    return choose(await observed(conn, model_id, processor_id),
                  await manual(conn, model_id, processor_id), await default(conn, processor_id))
