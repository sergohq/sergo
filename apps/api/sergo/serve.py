"""Startup: migrations, then the bootstrap, then the server. No manual setup.

This is the one command of the api service in docker compose: python -m sergo.serve
"""

import asyncio
import copy
import logging.config
from pathlib import Path

import uvicorn
from alembic import command
from alembic.config import Config
from uvicorn.config import LOGGING_CONFIG

from .access.bootstrap import bootstrap
from .core import config
from .core.db import dispose, search_runtime
from .search import opensearch

MIGRATIONS = Path(__file__).parent / "migrations"


def alembic_config() -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    cfg.set_main_option("sqlalchemy.url", config.DATABASE_URL)
    return cfg


def log_config() -> dict:
    # uvicorn configures only its own loggers. Left alone, info logs of sergo.* go nowhere
    cfg = copy.deepcopy(LOGGING_CONFIG)
    cfg["loggers"]["sergo"] = {"handlers": ["default"], "level": "INFO", "propagate": False}
    return cfg


async def _bootstrap() -> None:
    # Connections and clients made on this loop must not carry over to uvicorn's loop
    try:
        rt = search_runtime()
        # Apply the stored connection first, so a half-built OpenSearch index can be resumed
        await opensearch.apply(rt)
        await bootstrap(rt)
    finally:
        await dispose()


def main() -> None:
    # Gives the bootstrap's logs (the first admin password) the same format as uvicorn's. Before
    # this is configured, only warnings come out, unformatted
    logging.config.dictConfig(log_config())
    # alembic runs the migrations on its own sync connection, apart from the loop below
    command.upgrade(alembic_config(), "head")
    asyncio.run(_bootstrap())
    # The client IP that rate limits key on comes from the proxy's X-Forwarded-For. Which
    # proxies to trust is config.TRUSTED_PROXIES
    uvicorn.run("sergo.app:app", host="0.0.0.0", port=8000, log_config=log_config(),
                forwarded_allow_ips=config.TRUSTED_PROXIES)


if __name__ == "__main__":
    main()
