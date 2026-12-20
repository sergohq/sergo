"""The static tables, the change-tracking triggers and the database setting, in SQLAlchemy Core.

Tables derived from chunks and named by a fingerprint (dense store, lexical store, df
statistics) are not here. Each store module creates its own, because every new set of settings
adds a table.

The settings columns are split by what has to be redone when they change: index_config needs a
rebuild, and query_defaults applies from the next query. The table in README.md on changing
settings is the reference.

This module uses sqlalchemy only. A loader must be able to use `sergo_search.tables` and
`chunks` without the engine dependencies (tests/test_base_install.py checks this).
"""

import re

from sqlalchemy import (
    DDL,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Computed,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
    event,
    false,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB

from sergo_search.errors import ConfigError

# Naming convention: ix_<table>_<column> for an index, ck_<table>_<name> for a constraint. The
# dynamic indexes that store modules create follow it too
metadata = MetaData(
    naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "pk": "%(table_name)s_pkey",
    }
)

# The identifier rule for index definition names, embedder ids and the database name. The
# definition name and the database name go into OpenSearch remote names
# (`phys-<db>-<name>-<fp>-<n>`) as they are, so only lowercase letters, digits and `_` are
# accepted. The cap of 32 characters keeps a remote name under the OpenSearch limit (255 bytes)
# and a database name under the Postgres identifier limit (63 bytes). Store and index names are
# made from fingerprints alone and never contain these values
IDENTIFIER_PATTERN = r"^[a-z][a-z0-9_]{0,31}$"
_IDENTIFIER_RE = re.compile(IDENTIFIER_PATTERN)

# The same lists as backends.BACKENDS, embedders.APIS and rerankers.APIS. This module uses
# sqlalchemy only, so it keeps its own copy and does not import those modules
BACKENDS = ("opensearch", "postgres")
EMBEDDER_APIS = ("tei", "openai")
RERANKER_APIS = ("tei", "cohere")


def check_identifier(value: str, what: str) -> None:
    """Checks a name against the same rule as the CHECK constraint, before it reaches the database.

    The error reads better than a CHECK violation.
    """
    if not _IDENTIFIER_RE.match(value):
        raise ConfigError(f"{what} {value!r} must match {IDENTIFIER_PATTERN}")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


chunks = Table(
    "chunks",
    metadata,
    # The id the loader chooses. It is used as the document id in the backend index as it is,
    # which makes it the key that leads from a search result back to this row
    Column("id", Text, primary_key=True),
    # The id of the source document that was cut into chunks. No FK
    Column("document_id", Text, nullable=False),
    # The folder directly above the document. To filter by subfolders too, the caller expands
    # the folder tree and passes the ids: storing the list of ancestors would mean rewriting
    # every chunk below a folder each time it is moved. NULL for sources without folders (BEIR
    # and the like)
    Column("folder_id", Text, nullable=True),
    # A property of the chunk, not of one signal. Lexical weighs it differently from the text.
    # For dense, the loader prepends it to embed_text when wanted. Results show it in citations
    Column("title", Text, nullable=True),
    # The original text, shown to the user in citations
    Column("text", Text, nullable=False),
    # Replaces text as the lexical input. The title is indexed separately, so do not repeat it
    # here
    Column("lexical_text", Text, nullable=True),
    Column("skip_lexical", Boolean, nullable=False, server_default=false()),
    # The chunk is analyzed again when this differs from the value kept in the lexical store.
    # Title and text are hashed separately, so the same concatenated string with a different
    # boundary between the two gives a different value
    Column(
        "lexical_input_fp",
        Text,
        Computed(
            "md5(md5(coalesce(title, '')) || md5(coalesce(lexical_text, text)))", persisted=True
        ),
    ),
    # Replaces text as the embedding input. A model that produces dense and sparse in one
    # forward pass (BGE-M3) needs the same input for both, so both use this value. The embedder
    # adds passage_prefix
    Column("embed_text", Text, nullable=True),
    Column("skip_dense", Boolean, nullable=False, server_default=false()),
    Column("skip_sparse", Boolean, nullable=False, server_default=false()),
    # The chunk is embedded again when this differs from the value kept in the dense store. Do
    # not change the expression: every restored vector, which cost money to compute, would
    # become stale (tests/test_invariants.py pins it)
    Column("embed_input_fp", Text, Computed("md5(coalesce(embed_text, text))", persisted=True)),
    # Source-specific values that are not indexed, such as the page for a citation or the
    # dataset a chunk was loaded from
    Column("metadata", JSONB, nullable=False, server_default="{}"),
    # An empty string is rejected: it could mean "no override" or "empty input"
    CheckConstraint("title IS NULL OR title <> ''", name="title"),
    CheckConstraint("lexical_text IS NULL OR lexical_text <> ''", name="lexical_text"),
    CheckConstraint("embed_text IS NULL OR embed_text <> ''", name="embed_text"),
    Index(None, "document_id"),
    Index(None, "folder_id"),
)

embedders = Table(
    "embedders",
    metadata,
    # The name given at registration, which index definitions refer to. The vector table name
    # contains the fingerprint, not this value
    Column("id", Text, primary_key=True),
    # The next five columns determine the vectors produced: models.Embedder.fingerprint is made
    # of them. provider_model is the provider's name for the model. The server reports it, so
    # it is checked against the server before use. variant is for the same model with different
    # vectors (fp16, int8). Both are NOT NULL, because turning '' into NULL would change the
    # fingerprint
    Column("provider_model", Text, nullable=False),
    Column("variant", Text, nullable=False, server_default=""),
    Column("kind", Text, nullable=False),
    Column("dim", Integer, nullable=True),
    Column("passage_prefix", Text, nullable=False, server_default=""),
    # Added to query embeddings only, like "query: " for the e5 family
    Column("query_prefix", Text, nullable=False, server_default=""),
    # From here on: how the server is called. None of it is in the fingerprint, so a change
    # does not recompute vectors. api is the calling convention, that is, which client module
    # makes the call. Which provider supplies the key is up to the reference in api_key
    Column("api", Text, nullable=False),
    Column("endpoint", Text, nullable=False),
    # Sent as Authorization: Bearer. The key, or a reference to it. Runtime.resolve_key
    # resolves a reference right before the call. Without a resolver the value is sent as it is
    # (a test database holds plain keys)
    Column("api_key", Text, nullable=True),
    # Documents per request. It cannot exceed TEI's max_client_batch_size. A query embedding on
    # the same server waits for the request in progress to finish, so keep it small on a CPU
    # server
    Column("batch_size", Integer, nullable=False, server_default="8"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint(f"id ~ '{IDENTIFIER_PATTERN}'", name="id"),
    CheckConstraint("kind IN ('dense', 'sparse')", name="kind"),
    # A sparse vector spans the vocabulary, so it has no fixed dimension
    CheckConstraint("kind = 'sparse' OR (dim IS NOT NULL AND dim > 0)", name="dim"),
    CheckConstraint(_in("api", EMBEDDER_APIS), name="api"),
    CheckConstraint("batch_size > 0", name="batch_size"),
)

# Models that rescore the top candidates of a search. A definition names one by this id in
# rerank.reranker of its query_defaults. There is no FK, so that each query can pick another
# reranker. The row is checked to exist at query time
rerankers = Table(
    "rerankers",
    metadata,
    Column("id", Text, primary_key=True),
    # provider_model and variant determine the scores produced (models.Reranker.settings).
    # provider_model is the name the server reports for TEI, and the name sent in the request
    # for cohere
    Column("provider_model", Text, nullable=False),
    Column("variant", Text, nullable=False, server_default=""),
    # From here on: how the server is called. Not part of settings_fp
    Column("api", Text, nullable=False),
    Column("endpoint", Text, nullable=False),
    # Sent as Authorization: Bearer. NULL for a server run without a key (vLLM and the like).
    # May be a reference, as in embedders
    Column("api_key", Text, nullable=True),
    # Candidates per request. It cannot exceed TEI's max_client_batch_size (32 by default)
    Column("batch_size", Integer, nullable=False, server_default="32"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint(f"id ~ '{IDENTIFIER_PATTERN}'", name="id"),
    CheckConstraint(_in("api", RERANKER_APIS), name="api"),
    CheckConstraint("batch_size > 0", name="batch_size"),
)

index_defs = Table(
    "index_defs",
    metadata,
    # The name given at registration, under the same rule as embedder and reranker ids. Part of
    # the OpenSearch remote names
    Column("id", Text, primary_key=True),
    # From here on: settings. What to do after changing one is in the README.md table on
    # changing settings. The shape of the two JSON columns is in backends/<backend>/config.py
    Column("backend", Text, nullable=False),
    Column("dense_embedder_id", Text, ForeignKey("embedders.id"), nullable=True),
    Column("sparse_embedder_id", Text, ForeignKey("embedders.id"), nullable=True),
    Column("index_config", JSONB, nullable=False),
    Column("query_defaults", JSONB, nullable=False),
    # From here on: state, written by rebuild. The fingerprint of the settings the last
    # finished build used. A rebuild is needed when it differs from
    # models.IndexDef.desired_index_fp
    Column("applied_index_fp", Text, nullable=True),
    Column("built_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint(f"id ~ '{IDENTIFIER_PATTERN}'", name="id"),
    CheckConstraint(_in("backend", BACKENDS), name="backend"),
)

# Chunks not yet applied to the physical indexes and dense stores. A row means "look at this
# chunk again" and does not say what changed. Sync reads the current state of chunks, applies
# it and deletes the row. That is why a deleted chunk leaves a row of the same shape, and why
# there is no FK.
# seq keeps changes from being lost. Sync only deletes rows whose seq is still the one it read.
# If the same chunk changes again during processing, the trigger bumps seq and the row is picked
# up again next time
unsynced_chunks = Table(
    "unsynced_chunks",
    metadata,
    Column("chunk_id", Text, primary_key=True),
    Column("seq", BigInteger, Identity(), nullable=False),
    # Sync reads each batch with ORDER BY seq LIMIT. Without this index every read would sort
    # the whole queue, however large
    Index(None, "seq"),
)

# Chunks held for one definition because sync could not get its definition lock. This keeps a
# definition whose lock is held for long, as in step 2 of a rebuild, from stalling sync for the
# other definitions. The queue row is acked once the other definitions are done, and this
# definition's share stays here for the next sync that gets the lock. seq is the value read
# from the queue. Whoever handles a row only deletes it if seq is still the one it read, for the
# same reason as in unsynced_chunks
held_chunks = Table(
    "held_chunks",
    metadata,
    Column("index_id", Text, ForeignKey("index_defs.id", ondelete="CASCADE"), primary_key=True),
    Column("chunk_id", Text, primary_key=True),
    Column("seq", BigInteger, nullable=False),
)

# The size of each lexical store at the time its df statistics were counted. N of BM25 comes
# from here (backends/postgres/df_stats.py). df_total is the sum of df
# over the lexemes, which is also the sum of the distinct lexemes over the chunks: divided by
# chunk_count it gives the average length that BM25 normalizes by. NULL in a row counted before
# the column existed
lexical_stats = Table(
    "lexical_stats",
    metadata,
    Column("store", Text, primary_key=True),
    Column("chunk_count", BigInteger, nullable=False),
    Column("lexeme_count", BigInteger, nullable=False),
    Column("df_total", BigInteger),
    Column("built_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

# The setting the triggers' WHEN reads. A load transaction that runs
# `SET LOCAL search.track_unsynced = 'off'` leaves no rows, and only that transaction. A later
# rebuild brings everything in line. Used in place of DISABLE TRIGGER because it does not
# affect other sessions, needs no privileges and takes no lock
TRACK_UNSYNCED_SETTING = "search.track_unsynced"

# Statement-level triggers on chunks write the rows of unsynced_chunks. Row-level triggers
# cannot cope with a bulk load. A transition table needs one trigger per event, so there are
# three triggers, and two functions: one reads NEW, one reads OLD. The statements are kept
# apart because the driver cannot run several in one call
_TRACK_UNSYNCED_DDL = (
    """
CREATE OR REPLACE FUNCTION mark_unsynced_new() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO unsynced_chunks (chunk_id) SELECT id FROM new_rows
    ON CONFLICT (chunk_id) DO UPDATE SET seq = DEFAULT;
    RETURN NULL;
END $$
""",
    """
CREATE OR REPLACE FUNCTION mark_unsynced_old() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO unsynced_chunks (chunk_id) SELECT id FROM old_rows
    ON CONFLICT (chunk_id) DO UPDATE SET seq = DEFAULT;
    RETURN NULL;
END $$
""",
    *(
        f"""
CREATE OR REPLACE TRIGGER chunks_unsynced_{event_name.lower()} AFTER {event_name} ON chunks
    REFERENCING {kind} TABLE AS {rows} FOR EACH STATEMENT
    WHEN (current_setting('{TRACK_UNSYNCED_SETTING}', true) IS DISTINCT FROM 'off')
    EXECUTE FUNCTION mark_unsynced_{suffix}()
"""
        for event_name, kind, rows, suffix in (
            ("INSERT", "NEW", "new_rows", "new"),
            ("UPDATE", "NEW", "new_rows", "new"),
            ("DELETE", "OLD", "old_rows", "old"),
        )
    ),
)

# pgvector is not created here: the tables must be creatable on a Postgres without it. The
# code that needs it tries to create it with pgsql.pgvector_problem and carries on without it
# when that fails (dense_store)
for _stmt in _TRACK_UNSYNCED_DDL:
    event.listen(metadata, "after_create", DDL(_stmt))
