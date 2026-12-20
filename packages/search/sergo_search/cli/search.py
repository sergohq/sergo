"""The search command searches with one definition and shows the top results."""

from enum import StrEnum
from typing import Annotated, Any

import typer
from rich import box
from rich.console import Console
from rich.table import Table

from sergo_search import chunks, retrieval
from sergo_search.cli.common import IndexName, Overrides, coro, parse_overrides, runtime
from sergo_search.models import Filters, Hit


class Match(StrEnum):
    all = "all"
    any = "any"


@coro
async def search(
    ctx: typer.Context,
    index_name: IndexName,
    query: Annotated[str, typer.Argument(help="Query text")],
    top_k: Annotated[
        int | None,
        typer.Option(min=1, help="Number of results to show. Defaults to the definition's top_k"),
    ] = None,
    document_id: Annotated[
        list[str] | None,
        typer.Option(help="Search only within these documents. Can be given more than once"),
    ] = None,
    folder_id: Annotated[
        list[str] | None,
        typer.Option(
            help="Search only directly under these folders, not in their subfolders. Can be given "
            "more than once"
        ),
    ] = None,
    match: Annotated[
        Match,
        typer.Option(
            help="all requires both conditions, any requires either one (in these folders or "
            "among these documents)"
        ),
    ] = Match.all,
    overrides: Overrides = None,
) -> None:
    """Searches with one definition.

    Shows the result of fusing the per-signal ranks, or the order after rerank when rerank is on.
    """
    # An option that was not given can arrive as an empty list. In Filters an empty list means
    # "matches nothing", so it is turned into None
    filters = Filters(
        document_ids=document_id or None, folder_ids=folder_id or None, match=match.value
    )
    parsed = parse_overrides(overrides)
    async with runtime(ctx) as rt:
        hits = await retrieval.search(
            rt, index_name, query, top_k=top_k, filters=filters, overrides=parsed
        )
        async with rt.db.connect() as conn:
            rows = await chunks.fetch(conn, [h.chunk_id for h in hits])
    if not hits:
        typer.echo("no hits")
        return
    _print_hits(hits, rows)


def _print_hits(hits: list[Hit], rows: dict[str, Any]) -> None:
    """Prints the hits as a table. rows are the chunks rows by id (chunks.fetch)."""
    table = Table(box=box.SIMPLE)
    for col in ("#", "score", "signals", "chunk_id", "title", "text"):
        table.add_column(col, overflow="fold" if col == "chunk_id" else "ellipsis")
    for i, hit in enumerate(hits, 1):
        row = rows.get(hit.chunk_id)
        title = (row.title if row else None) or "-"
        body = row.text[:80] if row else "-"
        table.add_row(str(i), f"{hit.score:.4f}", _signals(hit), hit.chunk_id, title, body)
    Console().print(table)


def _signals(hit: Hit) -> str:
    """Returns the cell that explains a hit, such as "first:3 dense:1 lexical:4".

    It shows the explanation the adapter put in detail as is. Postgres puts the per-signal ranks
    there. With rerank on, the fused rank shows as first.
    """
    ranks = hit.detail.get("ranks", {})
    signals = " ".join(f"{signal}:{rank}" for signal, rank in sorted(ranks.items()))
    if "first_stage" in hit.detail:
        signals = f"first:{hit.detail['first_stage']['rank']} {signals}".strip()
    return signals
