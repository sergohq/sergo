"""The reranker commands register rerankers."""

from pathlib import Path
from typing import Annotated

import typer

from sergo_search import rerankers
from sergo_search.cli.common import api_key_from_env, coro, read_config, runtime
from sergo_search.models import Reranker

app = typer.Typer(no_args_is_help=True, help="Registers rerankers.")

# Keys that reranker add --config accepts. The id is an argument and api_key comes from an
# environment variable
_CONFIG_KEYS = {"provider_model", "variant", "api", "endpoint", "batch_size"}
_REQUIRED_KEYS = ("provider_model", "api", "endpoint")


@app.command("add")
@coro
async def add(
    ctx: typer.Context,
    reranker_id: Annotated[
        str,
        typer.Argument(
            metavar="ID",
            help="Reranker id. query_defaults.rerank.reranker of a definition points to it",
        ),
    ],
    config: Annotated[
        Path,
        typer.Option(
            "--config",
            exists=True,
            dir_okay=False,
            help="JSON. Required keys: provider_model, api, endpoint. Optional keys: variant, "
            "batch_size",
        ),
    ],
    api_key_env: Annotated[
        str | None,
        typer.Option(
            help="Environment variable to read the API key from. Only for servers that need a key"
        ),
    ] = None,
) -> None:
    """Registers a reranker.

    Refuses an id that already exists, because changing provider_model would change the scores
    of every definition that uses the reranker.
    """
    data = read_config(config, allowed=_CONFIG_KEYS, required=_REQUIRED_KEYS)
    r = Reranker(
        id=reranker_id,
        provider_model=data["provider_model"],
        variant=data.get("variant", ""),
        api=data["api"],
        endpoint=data["endpoint"],
        batch_size=data.get("batch_size", 32),
        api_key=api_key_from_env(api_key_env),
    )
    async with runtime(ctx) as rt, rt.db.begin() as conn:
        await rerankers.add(conn, r)
    typer.echo(f"reranker {r.id}: added")
