"""The beir commands load a BEIR evaluation set into chunks and run its queries.

The query results are written in the runs format.
"""

from pathlib import Path
from typing import Annotated

import typer

from sergo_search.cli.common import IndexName, Overrides, coro, parse_overrides, runtime
from sergo_search.evaluation import beir, runs

app = typer.Typer(no_args_is_help=True, help="Loads and runs BEIR evaluation sets.")

Dataset = Annotated[
    Path, typer.Argument(exists=True, file_okay=False, help="Dataset directory in BEIR format")
]
DatasetId = Annotated[
    str | None, typer.Option(help="Chunk id prefix. Defaults to the directory name")
]


@app.command("load")
@coro
async def load(
    ctx: typer.Context,
    dataset: Dataset,
    dataset_id: DatasetId = None,
    folder_id: Annotated[
        str | None,
        typer.Option(help="folder_id of every chunk. Defaults to the directory name"),
    ] = None,
    embed_title: Annotated[
        bool,
        typer.Option(
            "--embed-title/--no-embed-title", help="Prepend the title to the embedding input"
        ),
    ] = True,
    strip_html_comments: Annotated[
        bool,
        typer.Option(
            help="Remove HTML comments (page markers such as <!-- Page 3 -->) from the text "
            "before loading"
        ),
    ] = False,
    limit: Annotated[
        int | None,
        typer.Option(min=1, help="Load only the first N documents. For checking the connection"),
    ] = None,
    no_sync: Annotated[
        bool,
        typer.Option(
            "--no-sync", help="Do not queue the load for sync. Use when a rebuild follows"
        ),
    ] = False,
) -> None:
    """Loads the corpus into chunks. Existing chunks are overwritten only if they changed."""
    prefix = dataset_id or beir.default_dataset_id(dataset)
    folder = folder_id or beir.default_dataset_id(dataset)
    async with runtime(ctx) as rt, rt.db.begin() as conn:
        total = await beir.load_corpus(
            conn,
            dataset,
            dataset_id=prefix,
            folder_id=folder,
            embed_title=embed_title,
            strip_html_comments=strip_html_comments,
            limit=limit,
            no_sync=no_sync,
        )
    typer.echo(f"loaded {total} new or changed chunks as dataset {prefix} in folder {folder}")


@app.command("run")
@coro
async def run(
    ctx: typer.Context,
    dataset: Dataset,
    index_name: IndexName,
    out: Annotated[
        Path,
        typer.Option(
            file_okay=False,
            help="Directory to write RUN.json and results.jsonl to. Refused if it already "
            "holds results",
        ),
    ],
    dataset_id: DatasetId = None,
    dataset_name: Annotated[
        str | None,
        typer.Option(
            help="dataset in RUN.json. Defaults to the kind in DATASET.json and the directory name"
        ),
    ] = None,
    top_k: Annotated[
        int | None,
        typer.Option(
            min=1,
            help="Results to write per query, the upper bound of the scoring k. Defaults to the "
            "definition's top_k",
        ),
    ] = None,
    overrides: Overrides = None,
    system: Annotated[
        str, typer.Option(help="system in RUN.json. The viewer groups runs by it")
    ] = runs.SYSTEM,
    description: Annotated[
        str | None, typer.Option(help="One-line description in RUN.json")
    ] = None,
    limit: Annotated[
        int | None,
        typer.Option(min=1, help="Run only the first N queries. For checking the connection"),
    ] = None,
) -> None:
    """Runs the queries with one index definition and writes the runs format. Does not score."""
    parsed = parse_overrides(overrides)
    async with runtime(ctx) as rt:
        summary = await runs.run(
            rt,
            dataset,
            index_name,
            out,
            dataset_id=dataset_id or beir.default_dataset_id(dataset),
            dataset_name=dataset_name,
            top_k=top_k,
            overrides=parsed,
            system=system,
            description=description,
            limit=limit,
        )
    typer.echo(f"wrote {summary.queries} queries ({summary.errors} errors) to {summary.out}")
