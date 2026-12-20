"""The index commands create, inspect, build and drop index definitions."""

import asyncio
import json
from pathlib import Path
from typing import Annotated, Any

import typer
from rich import box
from rich.console import Console
from rich.table import Table
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_search import dense_store, indexes, sync
from sergo_search.cli.common import IndexName, IndexNames, coro, read_config, runtime
from sergo_search.config import dump
from sergo_search.models import Embedder, IndexDef, Reranker

app = typer.Typer(no_args_is_help=True, help="Manages index definitions and physical indexes.")

ConfigFile = Annotated[
    Path | None,
    typer.Option(
        "--config",
        exists=True,
        dir_okay=False,
        help="JSON. Give only the parts of index_config and query_defaults to change",
    ),
]


@app.command("list")
@coro
async def index_list(ctx: typer.Context) -> None:
    """Lists the definitions with the fingerprints of the last built config and the current one.

    status is one of three. ready means the two match, needs_rebuild means the config has changed
    and unbuilt means nothing has been built yet. A row that the current config model cannot read
    shows as invalid, with the reason below the table.
    """
    async with runtime(ctx) as rt, rt.db.connect() as conn:
        defs, unreadable = await indexes.load_readable(conn)
    table = Table(box=box.SIMPLE)
    for col in ("id", "backend", "status", "dense", "sparse", "reranker", "applied", "desired"):
        table.add_column(col, overflow="fold")
    for d in defs:
        table.add_row(
            d.id,
            d.backend,
            d.status,
            d.dense_embedder.id if d.dense_embedder else "-",
            d.sparse_embedder.id if d.sparse_embedder else "-",
            _reranker_cell(d),
            d.applied_index_fp or "-",
            d.desired_index_fp,
        )
    for index_name in unreadable:
        table.add_row(index_name, "-", "invalid", "-", "-", "-", "-", "-")
    Console().print(table)
    for message in unreadable.values():
        typer.secho(f"invalid: {message}", err=True, fg="yellow")


def _reranker_cell(d: IndexDef) -> str:
    """Returns the reranker column of index list: the id the definition names, or "-"."""
    rerank = d.query_defaults.rerank
    if not rerank.active:
        return "-"
    # A trailing ? marks an id with no matching row. Queries on such a definition are rejected
    return rerank.reranker if d.reranker else f"{rerank.reranker}?"


@app.command("create")
@coro
async def index_create(
    ctx: typer.Context,
    index_name: IndexName,
    backend: Annotated[str, typer.Argument(help="postgres · opensearch")],
    dense_embedder: Annotated[str | None, typer.Option(help="dense embedder id")] = None,
    sparse_embedder: Annotated[str | None, typer.Option(help="sparse embedder id")] = None,
    config: ConfigFile = None,
) -> None:
    """Creates a definition.

    The values in --config are merged over the backend defaults, so give only the keys to change.
    """
    data = read_config(config, allowed={"index_config", "query_defaults"})
    async with runtime(ctx) as rt, rt.db.begin() as conn:
        d = await indexes.create(
            conn,
            index_name,
            backend,
            dense_embedder=dense_embedder,
            sparse_embedder=sparse_embedder,
            **data,
        )
    typer.echo(f"{d.id}: created, run `index rebuild {d.id}` to build it")


@app.command("show")
@coro
async def index_show(ctx: typer.Context, index_name: IndexName) -> None:
    """Shows the full config of a definition with its fingerprints and store names, as JSON."""
    async with runtime(ctx) as rt, rt.db.connect() as conn:
        d = await indexes.load(conn, index_name)
        out = await _describe(conn, d)
    typer.echo(json.dumps(out, ensure_ascii=False, indent=2))


def _model_settings(model: Embedder | Reranker | None) -> dict[str, Any] | None:
    return {"id": model.id, **model.settings()} if model else None


async def _describe(conn: AsyncConnection, d: IndexDef) -> dict[str, Any]:
    """Returns what index show prints: the settings, fingerprints and physical names."""
    out: dict[str, Any] = {
        "id": d.id,
        "backend": d.backend,
        "status": d.status,
        "dense_embedder": _model_settings(d.dense_embedder),
        "sparse_embedder": _model_settings(d.sparse_embedder),
        "reranker": _model_settings(d.reranker),
        "index_config": dump(d.index_config),
        "query_defaults": dump(d.query_defaults),
        "applied_index_fp": d.applied_index_fp,
        "desired_index_fp": d.desired_index_fp,
        "settings_fp": d.settings_fp,
    }
    if d.dense_embedder:
        out["dense_store"] = dense_store.table_name(d.dense_embedder)
    if d.backend == "opensearch":
        from sergo_search.backends.opensearch import mapping

        out["build_fp"] = mapping.build_fp(d)
    if d.backend == "postgres":
        out.update(await _describe_postgres(conn, d))
    return out


async def _describe_postgres(conn: AsyncConnection, d: IndexDef) -> dict[str, Any]:
    """Returns the store and index names of a Postgres definition and the state of its df stats."""
    from sergo_search.backends.postgres import df_stats, lexical_store, write

    lexical = d.index_config.lexical
    store = lexical_store.table_name(lexical)
    out: dict[str, Any] = {"lexical_store": store}
    if d.dense_embedder:
        out["hnsw"] = write.hnsw_name(d)
    # Shows the chunk count at counting time next to the current one, to help decide when to
    # recount with build-df-stats
    stats = await df_stats.status(conn, lexical)
    if stats:
        current = await conn.scalar(text(f"SELECT count(*) FROM {store}"))
        out["df_stats"] = {**stats, "built_at": str(stats["built_at"]), "store_chunks": current}
    else:
        out["df_stats"] = None
    return out


@app.command("drop")
@coro
async def index_drop(ctx: typer.Context, index_names: IndexNames) -> None:
    """Drops definitions and their physical indexes.

    Also drops a lexical store that no definition uses any more. The dense store is kept.
    """
    async with runtime(ctx) as rt:
        for n in index_names:
            await indexes.drop(rt, n)
            typer.echo(f"{n}: dropped")


@app.command("rebuild")
@coro
async def index_rebuild(
    ctx: typer.Context,
    index_names: IndexNames,
    force: Annotated[
        bool,
        typer.Option(
            help="Build from scratch with no shortcuts. Use when adapter code changed the index "
            "structure. On Postgres, search is blocked meanwhile"
        ),
    ] = False,
) -> None:
    """Brings the physical index in line with the current config and chunks.

    OpenSearch prepares a new generation on the side and then moves the alias. If only the BM25
    values (k1, b) changed, it clones the current generation without loading the documents again.
    Otherwise it loads everything again. Postgres only reconciles the differences in the store.
    """
    async with runtime(ctx) as rt:
        for n in index_names:
            fp = await indexes.rebuild(rt, n, force=force)
            typer.echo(f"{n}: ready (index fp {fp})")


@app.command("build-df-stats")
@coro
async def index_build_df_stats(ctx: typer.Context, index_names: IndexNames) -> None:
    """Recounts the df stats of the lexical store behind Postgres definitions, without a rebuild.

    A rebuild recounts only when it filled the store, so use this after sync changed many chunks.
    The stats apply to every definition on the same store, so each store is counted once. The
    chunk count at counting time is in df_stats of index show.
    """
    from sergo_search.backends.postgres import df_stats

    async with runtime(ctx) as rt:
        async with rt.db.connect() as conn:
            defs = [await indexes.load(conn, n) for n in index_names]
        counted = await df_stats.recount(rt, defs)
    for n, (chunks_n, lexemes) in counted.items():
        typer.echo(f"{n}: df stats built ({chunks_n} chunks, {lexemes} lexemes)")


@app.command("sync")
@coro
async def index_sync(
    ctx: typer.Context,
    watch: Annotated[
        float | None,
        typer.Option(
            min=0.1,
            help="Interval in seconds. When given, keeps running at this interval (stop with "
            "Ctrl-C)",
        ),
    ] = None,
) -> None:
    """Applies only the changed chunks to the dense store and the physical indexes.

    This is the incremental counterpart of index rebuild.
    """
    async with runtime(ctx) as rt:
        while True:
            done = await sync.run(rt)
            if done:
                typer.echo(f"synced {done} chunks")
            if watch is None:
                return
            await asyncio.sleep(watch)
