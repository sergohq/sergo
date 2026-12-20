# sergo-search

sergo-search is a library that builds, maintains and searches physical indexes from index
definitions. The settings live in the database. The package reads them and brings the backend
(Postgres or OpenSearch) in line with them. Its CLI is the `sergo-search` command.

The Sergo application (`apps/api`) creates index definitions, embedders and rerankers through
this library and runs `sync` in the background. The package does not depend on the application
and can be used on its own.

This document is for people who use the package.

| Document | Contents |
|---|---|
| [docs/cli.md](docs/cli.md) | The `sergo-search` command: database setup, definitions, indexes, search, loading and running BEIR datasets, recreating a database |
| [docs/config.md](docs/config.md) | The settings keys of index definitions, embedders and rerankers: what each means and which values it takes |
| [docs/internals.md](docs/internals.md) | How the package works inside: fingerprints, status, locks, rebuild, sync |

## Install

| Install | Use |
|---|---|
| `sergo-search` | The schema and chunk writes only, for a package that only loads chunks. Installs sqlalchemy and psycopg and nothing else |
| `sergo-search[engine]` | Index build, search and sync on the Postgres backend, and the embedder and reranker clients |
| `sergo-search[opensearch]` | The OpenSearch backend |
| `sergo-search[kiwi]` | The Kiwi morphological analyzer |
| `sergo-search[cli]` | The `sergo-search` command |

- In this repository, `uv sync` at the root installs the package with its `opensearch`, `kiwi`
  and `cli` extras.
- Dense search on the Postgres backend needs pgvector 0.8 or later. `halfvec`, which holds
  vectors above 2000 dimensions, came in 0.7, and `hnsw.iterative_scan`, used by filtered dense
  search, came in 0.8.
- Without pgvector (stock Postgres, or a managed Postgres where the extension cannot be created)
  the schema, lexical search and the OpenSearch backend still work. The dense store then holds
  `real[]`, and creating a Postgres definition with a dense embedder raises `ConfigError`.
  `pgsql.pgvector_problem` decides whether pgvector is usable, and tries to create the extension
  when it is not there yet. Creating the schema (`metadata.create_all`) does not create the
  extension.
- The OpenSearch address comes from the environment variable `SEARCH_OPENSEARCH_URL` (default
  `http://127.0.0.1:9200`). A service can change it with
  `Runtime.use_opensearch(address, http_auth)`, which closes the open client so that the next use
  connects to the new address.
- An embedder is a TEI server or an OpenAI-compatible API. Its address and key are in its row of
  the `embedders` table.
- A reranker is a TEI server or a Cohere-compatible API. Its address and key are in its row of
  the `rerankers` table.

## Usage

Every function is async. The library borrows the database engine, the HTTP client and the
OpenSearch client from one `Runtime`. A FastAPI application creates one `Runtime` in its
lifespan, and a script opens and closes one with `Runtime.open`. When you create the engine
yourself and pass it as `Runtime(db)`, create it with
`create_async_engine(dsn, hide_parameters=True)`. Otherwise the SQL error of a failed write to an
embedder or reranker row prints the `api_key`. `Runtime.open` sets this option by default.

`api_key` may hold a reference, such as the name of an entry in a secret store, in place of the
key. Pass a resolver as `Runtime(db, resolve_key=...)` and it is called right before each call to
the server, and the key it returns is used for that call only. Without a resolver the value is
sent as it is. The resolver is an async function that takes the stored value and returns the key,
or None for a server that needs no key.

The example below needs a Postgres database, an OpenSearch cluster, a TEI embedding server on
port 8001 and a TEI reranker on port 8002. It writes to the database, so give it a database of
its own and not the application's (see [docs/cli.md](docs/cli.md)).

```python
import asyncio

from sergo_search import (
    Chunk,
    Embedder,
    Reranker,
    Runtime,
    embedders,
    indexes,
    metadata,
    rerankers,
    retrieval,
    sync,
    upsert_chunks,
)

DSN = "postgresql+psycopg://sergo:sergo@127.0.0.1:5432/search_test"


async def main() -> None:
    async with Runtime.open(DSN) as rt:
        async with rt.db.begin() as conn:
            await conn.run_sync(metadata.create_all)
            await embedders.add(
                conn,
                Embedder(
                    id="granite_small",
                    provider_model="onnx-community/granite-embedding-small-english-r2-ONNX",
                    variant="",
                    kind="dense",
                    dim=384,
                    passage_prefix="",
                    query_prefix="",
                    api="tei",
                    endpoint="http://127.0.0.1:8001",
                    batch_size=8,
                ),
            )
            await rerankers.add(
                conn,
                Reranker(
                    id="bge_m3",
                    provider_model="BAAI/bge-reranker-v2-m3",
                    variant="",
                    api="tei",
                    endpoint="http://127.0.0.1:8002",
                    batch_size=32,
                ),
            )
            # The given settings are merged over the backend defaults: give only the keys to change
            await indexes.create(
                conn,
                "os_hybrid",
                "opensearch",
                dense_embedder="granite_small",
                query_defaults={"dense": {"weight": 0.5}, "rerank": {"reranker": "bge_m3"}},
            )
            await upsert_chunks(
                conn,
                [
                    Chunk(
                        id="doc1#0",
                        document_id="doc1",
                        title="Release notes",
                        text="Version 2 adds hybrid search and reranking.",
                    )
                ],
            )

        await indexes.rebuild(rt, "os_hybrid")  # fills the vectors and builds the index
        hits = await retrieval.search(rt, "os_hybrid", "what is new in version 2?")
        # Turns rerank off for this query only. The definition stays as it is
        first_stage = await retrieval.search(
            rt,
            "os_hybrid",
            "what is new in version 2?",
            overrides={"rerank": {"reranker": None}},
        )
        print(hits, first_stage)
        await sync.run(rt)  # from here on, applies only the chunks that changed


asyncio.run(main())
```

| Function | What it does |
|---|---|
| `indexes.create(conn, index_name, backend, ...)` | Registers a definition. Raises `AlreadyExists` when the name is taken |
| `indexes.load(conn, index_name)`, `indexes.load_all(conn)` | Read definitions as `IndexDef` |
| `indexes.rebuild(rt, index_name, force=False)` | Fills the vectors and builds the physical index from the current settings and chunks |
| `indexes.update_query_defaults(conn, index_name, changes)` | Changes the settings used per query. `changes` is merged over the current values and goes through the same checks as at creation |
| `indexes.drop(rt, index_name)` | Drops the definition and its physical index. The dense store is kept |
| `upsert_chunks(conn, rows, no_sync=False)` | Upserts chunks by id. Only the rows that changed are written |
| `sync.run(rt)` | Applies only the changed chunks to the dense stores and the physical indexes. Returns how many it processed |
| `retrieval.search(rt, index_name, text, top_k=, filters=, overrides=)` | Searches with a definition and returns a list of `Hit`. With rerank on, the order is the one after rerank |
| `retrieval.apply_overrides(conn, d, overrides)` | Returns the definition with `overrides` merged into its `query_defaults`, carrying the reranker those settings name |

A function that takes `rt` opens its own transactions, and one that takes `conn` runs inside the
caller's transaction. The `rt` functions use several transactions per call (a commit per batch,
locks), so they cannot be wrapped in one transaction.

## Keeping an index in step

| Function | Cost | When |
|---|---|---|
| `indexes.rebuild` | Grows with the corpus. Small on OpenSearch when only the BM25 values changed, because the index is cloned | The first build, after a change to `index_config` or another setting that needs a rebuild, after a bulk load or a bulk delete |
| `sync.run` | Grows with the number of changes | Every other change, as part of normal operation |

- However chunks are written (`upsert_chunks`, psql), a trigger queues the change for sync.
- When a rebuild follows a bulk load, `upsert_chunks(..., no_sync=True)` turns the tracking off
  for that transaction only. The loaded data cannot be searched until the rebuild.
- A rebuild reuses the vectors that are already in the dense store and embeds only the missing
  ones. When it is interrupted, calling it again continues from where it stopped.
- Search keeps working during a rebuild. The new physical index is prepared on the side and
  search then switches to it. On OpenSearch, when only the BM25 values (`k1`, `b`) changed, the
  current index is cloned and no document is loaded again. The exception is `force=True` on
  Postgres, which blocks search on the store while its indexes are built again.
- A rebuild and a sync of the same definition can run at the same time. No change is lost, and
  the two never fill the vectors of the same embedder at once.
- The full load on OpenSearch runs under the definition lock. Meanwhile sync holds the chunks of
  that definition only and keeps applying changes to the other definitions. The held chunks go
  into the new index after the rebuild has finished
  ([docs/internals.md](docs/internals.md#sync)).

## Changing settings

To compare settings, create another definition under a different name and look at the two side
by side. To change a definition itself, edit the row with SQL and then call the function in the
table below. The keys are listed in [docs/config.md](docs/config.md).

| What changed | What to do next |
|---|---|
| `backend`, `dense_embedder_id`, `sparse_embedder_id`, `index_config` | `indexes.rebuild` |
| `query_defaults` | Nothing. The new values apply from the next query. `indexes.update_query_defaults` validates the values, which an edit with SQL does not |
| `provider_model`, `variant`, `kind`, `dim`, `passage_prefix` of an embedder | `indexes.rebuild`, which embeds everything again |
| `query_prefix`, `api`, `endpoint`, `api_key`, `batch_size` of an embedder | Nothing |
| Any column of a reranker | Nothing. The new values apply from the next query |

- `IndexDef.status` tells what has to be redone: `unbuilt`, `needs_rebuild` or `ready`. It
  compares `desired_index_fp`, the fingerprint of the current settings, with `applied_index_fp`,
  the one the last rebuild applied.
- Change a setting and change it back, and the status goes back too. It is the same as having
  changed nothing.
- A search on a definition that is `needs_rebuild` only logs a warning, and the old physical
  index answers. Postgres is different: it reads the stores of the new settings from the moment
  the settings change. Until the rebuild, a search there fails with `NotBuilt` or answers from a
  store that is not filled yet.
- An evaluation run (`sergo-search beir run`) refuses a definition that is not `ready`, because
  RUN.json would record settings that the answering index was not built from.
- When settings edited with SQL hold an unknown key or a value out of range, the definition
  cannot be read. `index list` shows it as `invalid`, and sync and drop stop until the row is
  fixed, because there is no telling which changes that definition still needs or which stores
  it uses.

## Search results

- `Hit.chunk_id` is `chunks.id`. Read the text and the title with `sergo_search.chunks.fetch`.
- With rerank on, `Hit.score` is the reranker score, which can be compared between backends as
  long as the reranker is the same. With rerank off it is the score the backend gave when it
  combined the signals, and must not be compared between backends.
- `Hit.detail["ranks"]` gives the rank of the chunk in each signal that had it among its
  candidates, as in `{"lexical": 3, "dense": 1}`. Both backends attach it. With rerank on,
  `Hit.detail["first_stage"]` adds the rank and the score before rerank.
- The number of results is `query_defaults.top_k` of the definition, and the `top_k` argument
  overrides it. `overrides` gives settings for this query only.
- To run one query against several definitions that share a dense embedder, make the vector once
  with `retrieval.query_vector(rt, d, text)`, build a
  `Query(text=..., vector=..., params=d.query_defaults)` for each definition and pass it to
  `retrieval.search_prepared(rt, d, q)`. Definitions with different embedders each need their
  own vector: `search_prepared` does not check that the vector came from the embedder of the
  definition. With overrides, pass the definition that `retrieval.apply_overrides` returns to
  both functions, because overrides that pick another reranker take effect only in that
  definition.
- `filters=Filters(document_ids=[...], folder_ids=[...])` narrows the scope. The values of one
  list are ORed and the fields are ANDed. With `match="any"` the fields are ORed too, which
  gives "in these folders, or one of these documents".
- A field that is `None` sets no condition. An empty list matches nothing. With `match="any"`,
  nothing matches only when every field that is set is empty.
- `folder_ids` matches only the documents directly in those folders. To include subfolders,
  expand the folder tree and pass all the ids.

## Errors

Every error the caller can fix is a subclass of `SearchError`. The classes are defined in
`sergo_search.errors` and exported from `sergo_search`.

| Exception | Meaning |
|---|---|
| `NotFound` | No definition, embedder or reranker has that name. Also a `LookupError` |
| `AlreadyExists` | The name is already taken. Also a `ValueError` |
| `ConfigError` | The settings are invalid, or the operation is not possible in the current state. Also a `ValueError` |
| `AnalyzerMismatch` | The analyzer version recorded in the definition is not the installed one. Filling the lexical store and searching both stop, because query tokens and index tokens would no longer match. A subclass of `ConfigError` |
| `NotBuilt` | No index or statistics have been built yet, or the store or the remote alias of the current settings is missing. A rebuild is needed |
| `EmbedderMismatch` | The embedder server does not serve the registered model, or its vectors have another shape |
| `RerankerMismatch` | The reranker server does not serve the registered model, or its response has another shape |

## Limits

- The name of an index definition, an embedder id and a reranker id have to match
  `^[a-z][a-z0-9_]{0,31}$`, because the definition name goes into OpenSearch index names as it
  is.
- When the model name the embedder server reports differs from `embedders.provider_model`, the
  package stops before it embeds anything.
- When query embedding uses the same TEI server as sync and rebuild, a search waits for the one
  batch in flight while they run. Keep `batch_size` small on a CPU server.
- The sparse signal has a place in the settings but is not implemented. A weight above 0 is
  rejected.

## License

Apache License 2.0, in [LICENSE](LICENSE). The rest of Sergo is under the Business Source License
1.1 ([LICENSE.md](../../LICENSE.md)); this package does not depend on it.
