"""The embedder commands register embedders."""

from pathlib import Path
from typing import Annotated

import typer

from sergo_search import dense_store, embedders
from sergo_search.cli.common import api_key_from_env, coro, read_config, runtime
from sergo_search.models import Embedder

app = typer.Typer(no_args_is_help=True, help="Registers embedders.")

# Keys that embedder add --config accepts. The id is an argument and api_key comes from an
# environment variable
_CONFIG_KEYS = {
    "provider_model",
    "variant",
    "kind",
    "dim",
    "passage_prefix",
    "query_prefix",
    "api",
    "endpoint",
    "batch_size",
}
_REQUIRED_KEYS = ("provider_model", "api", "endpoint")


@app.command("add")
@coro
async def add(
    ctx: typer.Context,
    embedder_id: Annotated[
        str,
        typer.Argument(metavar="ID", help="Embedder id, the name index definitions refer to"),
    ],
    config: Annotated[
        Path,
        typer.Option(
            "--config",
            exists=True,
            dir_okay=False,
            help="JSON. Required keys: provider_model, dim, api, endpoint. Optional keys: variant, "
            "kind, passage_prefix, query_prefix, batch_size",
        ),
    ],
    api_key_env: Annotated[
        str | None,
        typer.Option(
            help="Environment variable to read the API key from. Needed when api is openai"
        ),
    ] = None,
) -> None:
    """Registers an embedder.

    Refuses an id that already exists, because changing what goes into the fingerprint would
    change the vectors.
    """
    data = read_config(config, allowed=_CONFIG_KEYS, required=_REQUIRED_KEYS)
    e = Embedder(
        id=embedder_id,
        provider_model=data["provider_model"],
        variant=data.get("variant", ""),
        kind=data.get("kind", "dense"),
        dim=data.get("dim"),
        passage_prefix=data.get("passage_prefix", ""),
        query_prefix=data.get("query_prefix", ""),
        api=data["api"],
        endpoint=data["endpoint"],
        batch_size=data.get("batch_size", 8),
        api_key=api_key_from_env(api_key_env),
    )
    async with runtime(ctx) as rt, rt.db.begin() as conn:
        await embedders.add(conn, e)
    if e.kind == "dense":
        typer.echo(f"embedder {e.id}: vectors go to {dense_store.table_name(e)}")
    else:
        typer.echo(f"embedder {e.id}: added")
