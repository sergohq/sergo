# Internals

This document is for people who change the package. It covers only what spans several modules:
fingerprints and status, the order of the steps in rebuild and sync, locks and transactions. The
reasons behind the implementation of each store are in the docstring of its module, and the
docstring is the reference. How to use the package is in [../README.md](../README.md), and the
settings keys are in [config.md](config.md).

## Modules

| Module | What it does |
|---|---|
| `models.py` | The shared types (Embedder, Reranker, IndexDef, Chunk, Filters, Query, Hit) and the fingerprints. Imports no other module of the package |
| `tables.py` | The static tables, the change-tracking triggers and the identifier rule |
| `chunks.py` | Writes (upsert) and reads chunks |
| `config.py` | The shared part of the settings models: merging over the defaults, validation |
| `errors.py` | The exceptions. Every error the caller can fix is a SearchError |
| `pgsql.py` | SQL helpers, the pgvector check and the advisory locks |
| `runtime.py` | Lends out the database engine, the HTTP client and the OpenSearch client from one place |
| `retry.py` | Retry rules for remote API calls, shared by the openai embedder and the cohere reranker |
| `embedders/` | The embedder client modules (tei, openai), the check that the server serves the registered model, query embedding |
| `rerankers/` | The reranker client modules (tei, cohere), the check that the server serves the registered model, scoring of candidates |
| `dense_store.py` | The dense store `chunk_dense_<fp>` |
| `analyzers/` | Morphological analyzers that run in the app (kiwi) |
| `backends/<backend>/config.py` | The settings models of a backend. Defaults are set only here. The lexical settings of OpenSearch are one module per language in `lexical/` |
| `backends/<backend>/adapter.py` | The backend contract (`backends.Backend`) |
| `backends/postgres/` | The lexical store, the df statistics, the indexes on the stores, one query per signal |
| `backends/opensearch/` | Analyzers per language (`lexical/`), the body of a generation (`mapping.py`), remote index names (`names.py`), swapping the generation behind the alias by full load or clone (`write.py`), the hybrid query (`search.py`) |
| `indexes.py` | Loads, creates and drops index definitions, and runs the steps around the adapter call in a rebuild |
| `sync.py` | The incremental path, which applies only the changed chunks |
| `retrieval.py` | The search entry point: loads the definition, embeds the query, calls the adapter, reranks |
| `evaluation/` | Loads BEIR datasets and writes results in the runs format |
| `cli/` | The commands, one module per command group. Only argument parsing and output |

Dependencies flow one way. A backend does not import `indexes`, `sync` or `retrieval`: it gets
the definition as a `models.IndexDef` and never loads one itself.

```mermaid
flowchart TD
    evaluation --> retrieval
    evaluation --> indexes
    evaluation --> embedders
    evaluation --> rerankers
    retrieval --> indexes
    retrieval --> backends
    retrieval --> embedders
    retrieval --> rerankers
    sync --> indexes
    sync --> backends
    sync --> dense_store
    indexes --> backends
    indexes --> dense_store
    indexes --> rerankers
    backends --> dense_store
    backends --> analyzers
    dense_store --> embedders
```

- The graph shows the direct imports between these modules. `cli` sits on top and is left out:
  it imports `evaluation`, `retrieval`, `indexes`, `sync`, `dense_store`, `embedders` and
  `rerankers`, and backend modules for `index show` and `index build-df-stats`.
- The base modules are left out too: `models`, `tables`, `errors`, `config`, `pgsql`, `runtime`,
  `chunks` and `retry`. Most modules import them, and they import none of the modules in the
  graph. The one exception is `runtime`, which imports `backends/opensearch/client.py` inside a
  property, on first use of the OpenSearch client.
- `tables`, `chunks`, `models` and `errors` need sqlalchemy only, because the base install for
  loaders has to work with these modules alone (`tests/test_base_install.py` checks this).
- The public names of the package are imported by `sergo_search/__init__.py` when they are first
  accessed (PEP 562).

## Fingerprints and status

A fingerprint is a hash of settings, and it decides what has to be redone. Nothing records what
was changed and when, so there is no record that can drift from reality. Change a setting and
change it back, and the fingerprint is back too, so there is nothing left to do.

| Fingerprint | Made of | Used for |
|---|---|---|
| `Embedder.fingerprint` | model, variant, kind, dim, passage_prefix | The table name of the dense store. Never change what goes in (`tests/test_invariants.py` pins the value) |
| `IndexDef.desired_index_fp` | backend, index_config, the fingerprints of the two embedders | Deciding whether a rebuild is needed. A finished rebuild writes it to `index_defs.applied_index_fp` |
| `IndexDef.settings_fp` | Every value that affects search results. For the reranker only model and variant | The label of a run in RUN.json |
| OpenSearch `build_fp` | index_config without `lexical.similarity`, the fingerprints of the two embedders | The name of a generation. Deciding whether a clone is possible |
| Lexical store fingerprint | index_config.lexical, `lexical_store.LAYOUT` | The name of the lexical store. When the columns change, raise LAYOUT to move to a new store |
| HNSW fingerprint | index_config.dense | The name of the HNSW index on Postgres |

The status is nothing more than a comparison of `applied_index_fp` with `desired_index_fp`.

| Status | Condition |
|---|---|
| `unbuilt` | `applied_index_fp` is NULL |
| `needs_rebuild` | The two differ |
| `ready` | The two are equal |

The common layer does not deal with names. What answers queries and how settings are applied is
up to the adapter. So a setting that cannot be changed on an open index, such as the BM25 values
of OpenSearch, is like any other setting to the common layer: it needs a rebuild, and that is
all. There is no path that edits an index in place, because its state would have to be recorded
separately.

- The stored settings are always the whole set, merged with the defaults. So a fingerprint is
  computed from the values that are actually in effect.
- A fingerprint is computed from the stored JSON read with the current settings model and dumped
  again. So changing a model can change the fingerprint of old definitions.
  - Changing only the default of an existing field is safe. Old definitions use their stored
    value.
  - Adding a field fills the default into old rows too, which changes their fingerprint. In
    index_config, every existing definition then needs a rebuild, and until it runs Postgres
    reads the new store. In query_defaults, only settings_fp changes.
  - Removing or renaming a field leaves a key in old rows that the model does not know, so the
    rows cannot be read. Ship an UPDATE that fixes the old rows together with the model change.
- When a row cannot be read, the read-only callers (`index list`, the HNSW warning of create)
  leave it out and carry on (`indexes.load_readable`). The cleanup of a rebuild is skipped,
  because there is no telling which stores that definition uses. sync and drop stop until the
  row is fixed (`indexes.load_all`): they must not ack a change that the definition still needs,
  or drop a store it uses.
- The name rule `^[a-z][a-z0-9_]{0,31}$` exists because the definition name and the database
  name go into OpenSearch remote names as they are. The cap of 32 characters keeps a remote name
  under the OpenSearch limit of 255 bytes. The names of stores and of their indexes are made
  from fingerprints alone.
- When a definition is edited in place with SQL, a Postgres search reads the stores of the
  current settings until the rebuild. Those stores do not exist yet or are not filled yet. To
  compare settings, it is safer to create another definition under a different name.

### Remote index names and the database name

OpenSearch lives outside the database. When several databases share one cluster, definitions
with the same name would collide on one remote index, and the cleanup of a rebuild in one
database would delete the index of another. So the remote names include the database name.
Postgres needs no such prefix, because the database is the boundary.

| Name | Shape |
|---|---|
| alias | `phys-<db>-<definition>`. Fixed per definition. Queries and sync use this name |
| generation | `phys-<db>-<definition>-<build_fp>-<n>`. The actual index behind the alias |

The alias does not depend on the settings, so a query that loaded the definition just before a
rebuild still searches under the same name.

The prefix is not a setting of its own. It is always the database name, so the names follow the
same rule in every database and with every DSN. The database name is read from the server with
`current_database()` and not from the DSN (`Runtime.db_name()`), because the name in a DSN can
differ from the real one, as with a PgBouncer alias. The separator `-` is a character that the
identifier rule does not allow, so the boundary between the database name and the definition
name stays clear. Renaming the database changes the remote names: rebuild the OpenSearch
definitions and delete the old indexes yourself.

## rebuild

`indexes.rebuild` runs three steps, one function each.

1. `_prepare_rebuild` fills the dense store (`dense_store.fill`) and runs the adapter's
   `prepare`. Every batch is committed, so an interrupted run can continue. Embedding happens
   here, and so does the store preparation on Postgres: the lexical store, the df statistics,
   the GIN index and the HNSW index.
2. `_apply_rebuild` takes the definition lock and loads the definition again. If the settings
   changed in the meantime, it stops. Otherwise it applies the current settings with the
   adapter's `rebuild` and then writes `applied_index_fp`. The full load of OpenSearch and the
   comparison of the whole corpus on Postgres are in this step, so this step grows with the
   corpus as well.
3. `_drop_stale` runs after the commit, in a separate transaction, and drops the old physical
   index and the stores nothing uses. It takes the definition lock and sets a short
   `lock_timeout` (`indexes.DROP_LOCK_TIMEOUT`, 5 seconds). The adapter decides what to keep,
   under the lock, by looking at what actually answers queries. On OpenSearch that is the
   generation the alias points at. If another rebuild moved the alias between steps 2 and 3, the
   generation it moved to is the one that is kept.

- OpenSearch prepares a new generation on the side and then moves the alias. The old generation
  answers queries while the new one is prepared. If the rebuild is interrupted, the alias and
  `applied_index_fp` are unchanged, so it is as if nothing had happened. A half-built generation
  has no alias, so the next cleanup deletes it.
- A generation is prepared in one of two ways. When the current generation has the same
  `build_fp` and only the similarity actually set on it differs, it is cloned. In every other
  case all chunks are loaded into a new index. That includes the case where the settings did not
  change at all, because a rebuild is also how the index catches up with chunks after a bulk
  load.
- Postgres keeps no copy, so a rebuild only reconciles the differences in the stores.
- Step 2 runs with the definition lock held. If the full load of OpenSearch ran outside the
  lock, sync could write a chunk that the load had already passed to the old generation and ack
  it, and that change would be missing from the new generation. Meanwhile sync holds the chunks
  of this definition and keeps applying changes to the other definitions (see [sync](#sync)).
  The definition itself pays for this: until step 2 ends, its old generation answers with the
  old state, without the changes made in the meantime. A full load of 33M passages took 40
  minutes in our test.
- The cleanup (step 3) is a separate transaction to avoid a deadlock. Dropping the old index in
  the same transaction makes each side wait for the other: this side waits for ACCESS EXCLUSIVE
  on the old index, and a query that reads that index waits for ACCESS SHARE on chunks. When the
  cleanup does not get its lock within `lock_timeout`, it leaves the old objects and the next
  rebuild drops them.
- `force` builds from scratch with no shortcuts. OpenSearch does not clone. Postgres drops the
  indexes and builds them again, and search on that store is blocked meanwhile.

### OpenSearch clone

A clone is used when only the BM25 values (`lexical.similarity`) changed. Similarity cannot be
changed on an open index, but a clone can take it as a setting of the target. The definition
lock is held, so sync holds the chunks of this definition meanwhile and does not write to the
source.

1. Put a write block on the source (the current generation) and flush it. The source keeps
   answering queries.
2. Clone with the new similarity. The clone hard-links the segments, so no document or vector is
   sent again. On a file system without hard links the segments are copied. The target inherits
   the write block of the source, so the clone settings remove it.
3. Remove the write block from the source. This happens even when the clone fails.
4. Move the alias to the target, with remove and add in one request.

## sync

When chunks change, statement-level triggers leave the ids in `unsynced_chunks`. `sync.run`
reads 128 of them at a time and takes each batch through three steps, one function each. It
fills the vectors (`_sync_dense_stores`), calls the adapter's sync for every definition under
its definition lock (`_apply_to_all`), and acks (`_ack`). The reason for each step is in the
docstring of sync.py.

The definition lock is tried without waiting (`pg_try_advisory_xact_lock`), because step 2 of a
rebuild holds it for its whole load. Waiting would stop the batch there, and since a batch is
acked as a whole, sync would stall for every other definition too. For a definition whose lock
is busy, the chunks are held in `held_chunks` as (definition, chunk, seq). The batch is applied
to the remaining definitions and then acked.

- Held chunks are handled by the next sync that gets the lock of that definition, together with
  the batch it is working on. Once the queue is empty, sync goes over `held_chunks` one more
  time. Having the lock means the rebuild has committed. So a change to a chunk that the load
  had already passed still reaches the new generation.
- A held row is deleted only if its seq is still the one that was read. If another worker held
  the same chunk again in the meantime, the seq is higher and the row stays.
- For a definition that has not been built yet, held chunks are deleted without being applied.
  This is a definition whose rebuild failed and left it unbuilt, and the next rebuild loads
  everything. When a definition is dropped, its held rows go with it through the foreign key.
- A failure in any step means no ack, so the rows stay, and the rows that stay are what is tried
  again. The vectors already made are kept and index writes are idempotent, so there is no state
  column. A batch that keeps failing blocks the queue until the cause is fixed.
- seq keeps changes from being lost. When a chunk changes again while it is being processed, the
  trigger raises its seq. The seq then differs from the one the ack read, so the row is not
  deleted and is processed in the next round.
- Both picking a batch (`pending`) and the ack use `FOR UPDATE SKIP LOCKED`. A locked row is one
  whose seq was raised by the trigger of a load transaction that has not committed yet. If only
  the ack skipped such rows and the pick did not, sync would process the same batch over and
  over until the load commits. A row skipped by the pick is processed in a round after the load
  has committed.
- The WHEN condition of the triggers reads the setting `search.track_unsynced`. When a rebuild
  will bring everything in line after a bulk load, `SET LOCAL search.track_unsynced = 'off'`
  turns the tracking off for that transaction.

## Locks and transactions

An advisory lock is taken on two integer keys, (kind, `hashtext(name)`). The helpers are in
`pgsql.py`.

| Lock | Name | Taken by |
|---|---|---|
| Definition | Definition name | Steps 2 and 3 of rebuild, drop, and step 2 of sync, which tries it without waiting. A transaction lock |
| Dense store | Table name | `dense_store.fill` and `dense_store.sync`, so that the same chunk is not embedded twice. The Postgres `prepare` also takes it to build the filter btree indexes and the HNSW index. A session lock |
| Lexical store | Table name | Filling the lexical store, building its GIN index, counting the df statistics. A session lock |

- When both locks are needed, the definition lock is always taken first and the store lock
  second. Holding a store lock while waiting for a definition lock can deadlock: the holder of
  the definition lock may be waiting, on another connection, for that store lock. This deadlock
  spans two connections, so Postgres cannot detect it.
- A remote write is called inside a Postgres transaction, but a rollback does not undo it. So
  the Postgres write that records `applied_index_fp` comes after the remote write (the alias
  move). A generation left behind on the remote is found by the cleanup step, which matches the
  names against a pattern and deletes the ones without the alias.
- A function that takes `rt` opens its own transactions, and one that takes `conn` runs inside
  the caller's transaction.
- A search on OpenSearch opens no Postgres transaction. Holding a connection during the remote
  call would exhaust the connection pool of a service. Rerank follows the same rule: it reads
  the text of the candidates on a short-lived connection and gives the connection back before
  it calls the reranker.

## Stores

A store is a table derived from chunks, with the fingerprint of its settings in its name. It
belongs to those settings and not to a definition. So definitions with the same settings share a
store, and a store stays when a definition is dropped as long as another definition uses it.

| Store | Owner | Cleanup |
|---|---|---|
| `chunk_dense_<fp>` | The embedder | Never dropped automatically, because the vectors cost money to compute |
| `chunk_lexical_<fp>` and its GIN index | The `lexical` settings of Postgres | The cleanup step of rebuild and drop goes through the list of Postgres definitions and drops what none of them uses |
| `lexical_df_<fp>` and its `lexical_stats` row | The lexical store | Same as above |
| HNSW index `ix_chunk_dense_<fp>_hnsw_<fp>` | The dense store and the `dense` settings | Same as above |

- Whether a row of a store is stale is decided by comparing it with the computed columns of
  chunks, `embed_input_fp` and `lexical_input_fp`.
- Both stores copy the filter columns (`document_id`, `folder_id`) and have a btree index on
  each. A chunk whose filter values alone changed, as when its folder is moved, does not count
  as stale, so fill and sync bring those values in line separately (`pgsql.copy_filters`).
- Why the dense store copies the filter columns, and the reason for its TOAST setting and other
  choices, are in the docstring of dense_store.py. Why the lexical store copies them, and the
  reasons behind the weight labels and the analyzer, are in the docstring of lexical_store.py.

## Things that look removable but are needed

- The ack by seq and the statement-level triggers. The ack deletes only the rows whose seq is
  still the one that was read, so a change that arrives during processing is not lost. A trigger
  per statement, and not per row, is what lets the tracking cope with a bulk load.
- `SKIP LOCKED` in `sync.pending`. Without it, sync keeps processing the same batch again for as
  long as a load transaction holds locks on those rows.
- Step 2 of sync loads the definition again and brings the vectors in line once more
  (`sync._apply`). A rebuild may have finished in the meantime, and the settings or the embedder
  may have changed with it.
- The OpenSearch sync checks first that the alias exists (`_require_alias` in
  `backends/opensearch/write.py`). A bulk request to a name that does not exist makes OpenSearch
  create an index automatically, and what was written is lost without any error.
- The n of a new generation comes from the names that actually exist in the cluster
  (`_generations`), not from the serving generation plus one. A generation left behind by an
  interrupted rebuild has no alias but still holds its name, and creating an index under that
  name again would fail.
- The alias moves with remove and add in one request (`_move_alias`). With two requests there
  would be a moment when the alias points at nothing and queries fail.
- Whether to clone is decided from the name (`build_fp`) and the settings (similarity) of the
  actual generation, not from `applied_index_fp` in the database (`_only_similarity_differs`).
  When the commit in the database fails after the alias has moved, the two disagree.
- Name patterns are anchored and compared against the whole name (`names.generation_pattern`,
  and `TABLE_PATTERN` and `HNSW_PATTERN` on Postgres). With a prefix comparison, the cleanup of
  definition `a` would also delete the indexes of `a_b`.
- `toast_tuple_target` on the dense store (`dense_store.TOAST_TUPLE_TARGET`). It keeps the
  vectors in the heap. The planner costs a seq scan from the heap alone, so with the vectors in
  TOAST it can pick that scan over HNSW.
- `halfvec` above 2000 dimensions (`dense_store.vector_type`). The HNSW index of pgvector takes
  at most 2000 dimensions for `vector` and 4000 for `halfvec`.
- The CAST in the dense query and the operator class of the HNSW index both follow the type of
  the store (`dense_store.vector_type`). When they do not match the column, the HNSW index is
  not used.
- The CAST for writing vectors is read from the actual column type of the store
  (`dense_store.column_type`), not computed from the dimension. A store created without pgvector
  holds `real[]`. `dense_store.use_pgvector` changes the type before a Postgres definition uses
  that store.
- `hnsw.iterative_scan = relaxed_order`, set only when the query has a filter, and the sort that
  follows it. With a filter, the HNSW index filters after it scanned `ef_search` entries and
  cannot fill `fetch` rows without an iterative scan. `relaxed_order` can return rows slightly
  out of order, so the rows are sorted again.
- A vector is stored with the `embed_input_fp` that was read together with its input
  (`dense_store._upsert_batch`). Computing the value again at write time would mark the stale
  vector of a chunk that changed in between as current.
- The lexical query casts the lexemes to tsquery directly and does not normalize them again with
  `to_tsquery` (`_query` in `backends/postgres/search.py`). Normalizing twice can cut a stem a
  second time.
