"""The sergo-search CLI: test database setup, index management, search and BEIR evaluation runs.

app.py assembles the command, and each command group is the module of the same name (db,
embedder, reranker, index, search, beir). The CLI does not score. It only writes result files,
and an external scorer computes the scores, so that the metric definitions stay in one place.
"""


def main() -> None:
    """Console script entry point.

    The CLI is an extra, so an install without typer prints a hint and exits.
    """
    try:
        from sergo_search.cli.app import app
    except ModuleNotFoundError as e:
        if e.name not in ("typer", "rich"):
            raise
        raise SystemExit(
            f"sergo-search CLI needs extra packages: pip install 'sergo-search[cli]' ({e})"
        )
    app()
