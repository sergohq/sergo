"""Assembles the sergo-search command from the root options (--dsn, --db, -v) and command groups.

Each group is the module of the same name in this package.

    db        create the tables, register the default index definitions
    embedder  register an embedder
    reranker  register a reranker
    index     create, show and drop definitions, build physical indexes (rebuild, sync)
    search    search with a definition and show the top results
    beir      load and run BEIR evaluation sets

--dsn and --db go before the subcommand (sergo-search --db mydb index rebuild ...). Both can
also come from environment variables.
"""

import logging
from typing import Annotated

import typer
from sqlalchemy import make_url

from sergo_search.cli import beir, db, embedder, index, reranker, search
from sergo_search.cli.common import DEFAULT_DSN, CliContext, Database, Dsn

app = typer.Typer(no_args_is_help=True, add_completion=False)
app.add_typer(db.app, name="db")
app.add_typer(embedder.app, name="embedder")
app.add_typer(reranker.app, name="reranker")
app.add_typer(index.app, name="index")
app.command("search")(search.search)
app.add_typer(beir.app, name="beir")


@app.callback()
def main(
    ctx: typer.Context,
    dsn: Dsn = DEFAULT_DSN,
    database: Database = None,
    verbose: Annotated[bool, typer.Option("-v", "--verbose")] = False,
) -> None:
    """Manages indexes and runs searches."""
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    # httpx and opensearch-py log every request at INFO, which buries the progress logs
    for name in ("httpx", "opensearch"):
        logging.getLogger(name).setLevel(logging.WARNING)
    url = make_url(dsn)
    ctx.obj = CliContext(url=url if database is None else url.set(database=database))
