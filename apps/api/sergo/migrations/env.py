"""Alembic entry point: three MetaData objects in one DB.

The api's tables (sergo.core.tables), the search tables (sergo_search.tables) and the processor
tables (sergo_processor.tables) live in different packages, each with its own MetaData.
target_metadata is a list so that autogenerate sees all three. The connection URL is set on the
Config by the api (serve.py), or read from the SERGO_DATABASE_URL environment variable when
alembic is run by hand.
"""

import os

from alembic import context
from sqlalchemy import engine_from_config, pool

from sergo.core.tables import metadata as sergo_metadata
from sergo_processor.tables import metadata as processor_metadata
from sergo_search.tables import metadata as search_metadata

config = context.config

if not config.get_main_option("sqlalchemy.url"):
    config.set_main_option("sqlalchemy.url", os.environ["SERGO_DATABASE_URL"])

target_metadata = [sergo_metadata, search_metadata, processor_metadata]


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
