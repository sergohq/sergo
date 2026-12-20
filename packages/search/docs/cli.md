# CLI

The `sergo-search` command sets up a test database, manages index definitions and physical
indexes, runs searches, and loads and runs BEIR evaluation sets. It does not score. It only
writes result files, and an external scorer, which is not part of this package, computes the
scores.

The Sergo application manages index definitions, embedders and rerankers through its admin
screens and API. This CLI is for working with the library directly: experiments, BEIR evaluation
runs and inspection.

```
sergo-search [--dsn URL] [--db NAME] [-v] COMMAND
  db init               create the tables and register the default definitions
                        (--create also creates the database)
  embedder add          register an embedder
  reranker add          register a reranker
  index create          create a definition. Give only the settings to change, as JSON
  index show            full settings of a definition, its fingerprints and store names
  index list            per definition, the fingerprints of the last built and current settings
  index rebuild         fill the vectors and bring the physical index in line with chunks (full)
  index sync            apply only the changed chunks (incremental)
  index build-df-stats  recount only the df statistics of a Postgres lexical store
  index drop            drop definitions and their physical indexes
  search                search with a definition and show the top results
  beir load             BEIR corpus → chunks
  beir run              run the BEIR queries and write the results in the runs format
```

- `--dsn` and `--db` go before the subcommand. The DSN can also come from the environment
  variable `SEARCH_DATABASE_URL`, and the database name from `SEARCH_DATABASE`. The default DSN is
  `postgresql+psycopg://sergo:sergo@127.0.0.1:5432/sergo`, which is the `postgres` service of the
  root `compose.yaml` with its database `sergo`.
- That default database is the application's own. Reading from it is fine (`index list`,
  `index show`). For anything that writes (`db init`, `beir load`, `embedder add`,
  `index create`), use a separate database with `--db` or `SEARCH_DATABASE`. Test chunks would
  otherwise land next to real documents. The application also keeps a provider reference in
  `api_key` where the CLI stores the key itself, so neither side can call the other's embedders
  and rerankers that need a key.
- The OpenSearch address comes from `SEARCH_OPENSEARCH_URL`. The default,
  `http://127.0.0.1:9200`, is where the `opensearch` service of compose listens.
- The CLI reads no other variables of its own, apart from the one you name with `--api-key-env`.
  It does not read `.env`, so export the variables in your shell.
- `-v` turns on debug logging.
- An error you can fix (a missing definition, wrong settings, an index that is not built yet and
  so on) prints one line, `error: ...`, and ends with exit code 1.

## Usage

Run the commands from the repository root.

```bash
docker compose up -d postgres
uv sync
export SEARCH_DATABASE=search_test
uv run sergo-search db init --create
uv run sergo-search beir load --no-sync path/to/miracl-en-10k
uv run sergo-search index rebuild pg_default
uv run sergo-search search pg_default "When did Marxism develop?"
uv run sergo-search beir run path/to/miracl-en-10k pg_default \
  --out runs/retriever/miracl-en-10k/2026-10-01_pg-default

# The OpenSearch backend is a compose profile: put COMPOSE_PROFILES=opensearch in .env first
docker compose up -d opensearch
uv run sergo-search index rebuild os_default
```

- `uv sync` at the root installs this package with its `opensearch`, `kiwi` and `cli` extras.
- `docker compose up -d` without a service name starts the whole application. The CLI needs only
  `postgres`, plus `opensearch` and `embedder` when you use them. Those two are profiles of the
  root `compose.yaml`. To have both, put `COMPOSE_PROFILES=opensearch,embedder` in `.env`.
- No dataset ships with the source. `path/to/miracl-en-10k` stands for a directory in BEIR
  format. Its layout is under [Loading a BEIR dataset](#loading-a-beir-dataset).
- `db init` is safe to run again. It creates the tables that are missing and leaves existing
  ones as they are. It registers two default definitions and does not touch a name that already
  exists. With `--no-seed` it registers none.
  - `pg_default`: the Postgres defaults as they are. Lexical `english`, no analyzer, lexical
    scored with BM25.
  - `os_default`: the OpenSearch defaults as they are. BM25 with `english` (porter2) and nothing
    else.
  - Neither has an embedder, so a rebuild does not embed the corpus.
- Dense search on the Postgres backend needs pgvector. The `postgres` service of compose runs the
  `pgvector/pgvector:pg17` image, so it is there. On another server, `db init` tries to create the
  extension and prints the reason in one line when it cannot (README "Install").
- The `opensearch` service runs the official image without plugins. The `nori` analyzer needs
  the `analysis-nori` plugin, so use an image that has it before you create a `nori` definition.
- The heap of the `opensearch` service is 512 MB (`SEARCH_OPENSEARCH_HEAP`). That is enough for
  sample corpora. The full MIRACL-en corpus (32.9M passages) was built with a 2 GB heap. When
  you raise the heap, raise the memory limit (`SEARCH_OPENSEARCH_MEM`) with it.

### Definitions and embedders

```bash
uv run sergo-search embedder add granite_small --config granite_small.json
uv run sergo-search embedder add oai_3_large --config oai.json --api-key-env OPENAI_API_KEY
uv run sergo-search index create kw_os opensearch --dense-embedder oai_3_large --config kw_os.json
uv run sergo-search index show kw_os
```

`granite_small.json`, for the `embedder` service of compose:

```json
{"provider_model": "onnx-community/granite-embedding-small-english-r2-ONNX", "dim": 384,
 "api": "tei", "endpoint": "http://127.0.0.1:8001"}
```

An e5 model takes prefixes as well: `"passage_prefix": "passage: ", "query_prefix": "query: "`.

`oai.json`:

```json
{"provider_model": "text-embedding-3-large", "dim": 3072, "api": "openai",
 "endpoint": "https://api.openai.com/v1", "batch_size": 256}
```

- `embedder add --config` takes `provider_model`, `api` and `endpoint`, and `dim` for a dense
  embedder. Optional keys are `variant`, `kind`, `passage_prefix`, `query_prefix` and
  `batch_size`. The API key does not go into the file: it is read from the environment variable
  named with `--api-key-env`. An id that already exists is refused.
- The `embedder` service is a TEI server on `127.0.0.1:8001`. It serves
  `onnx-community/granite-embedding-small-english-r2-ONNX` unless `SEARCH_EMBED_ARGS` in `.env`
  gives other TEI arguments. The first start downloads the model, so the service takes a while to
  become healthy.
- `index create --config` holds only the keys of `index_config` and `query_defaults` to change.
  Everything else keeps the backend default. The keys are listed in [config.md](config.md).
- `index drop` drops the definition, its physical index, and any lexical store that no
  definition uses any more. The dense store is kept.

### Reranker

```bash
uv run sergo-search reranker add bge_m3 --config bge_m3.json
uv run sergo-search index create kw_rr postgres --config kw_rr.json
uv run sergo-search search kw_rr "When did Marxism develop?"
uv run sergo-search search kw_rr "When did Marxism develop?" \
  --overrides '{"rerank": {"reranker": null}}'
```

`bge_m3.json`:

```json
{"provider_model": "BAAI/bge-reranker-v2-m3", "api": "tei", "endpoint": "http://127.0.0.1:8002"}
```

`kw_rr.json`:

```json
{"query_defaults": {"rerank": {"reranker": "bge_m3", "candidates": 50}}}
```

- The compose file has no reranker service. A reranker is any endpoint you run yourself or
  subscribe to: a TEI server that serves a cross-encoder model, or a Cohere-compatible `/rerank`
  API. The example assumes a TEI server on port 8002.
- `reranker add --config` takes `provider_model`, `api` and `endpoint`. Optional keys are
  `variant` and `batch_size`. The API key is read from the environment variable named with
  `--api-key-env`. An id that already exists is refused.
- For a Cohere-compatible API, set `api` to `cohere` and `endpoint` to everything before
  `/rerank` (for example `https://api.cohere.com/v2`, or `http://host:8000/v1` for vLLM).
- To turn rerank on for an existing definition, edit its `query_defaults` with SQL, or call
  `indexes.update_query_defaults`, which also validates the values. No rebuild is needed.
- TEI truncates input over the model limit, which applies to the query and the document together,
  and scores what is left.
- TEI on CPU takes about 0.9 s per candidate with bge-reranker-v2-m3. Use such a server to check
  the connection, and run evaluations against a GPU server or an API.
- TEI warms up at its `--max-batch-tokens` size when it starts. With the same model on CPU,
  resident memory was 4.6 GB at 512. At 2048 and at the default (16384) the server ran out of a
  6 GB memory limit during warmup.

### A separate database per experiment

```bash
uv run sergo-search --db miracl_ko db init --create
uv run sergo-search --db miracl_ko beir load --no-sync path/to/miracl-ko-10k
uv run sergo-search --db miracl_ko index rebuild pg_default
```

- `--db` replaces only the database name in `--dsn`. `SEARCH_DATABASE` does the same for every
  command of a shell session.
- `db init --create` creates the database on the same server when it does not exist.
- OpenSearch index names include the database name (the alias is `phys-<db>-<definition>`). So
  several databases can share one OpenSearch cluster without their names colliding. For the same
  reason the name of a database that uses OpenSearch has to follow the identifier rule
  (`^[a-z][a-z0-9_]{0,31}$`). `db init --create` accepts only such names.

## Indexes

- `index rebuild <definition>...` builds everything again, and `index sync` applies only the
  changed chunks. Use rebuild after a bulk load and sync otherwise. `sync --watch <seconds>`
  keeps running at that interval.
- On OpenSearch, a rebuild prepares a new generation on the side, behind the alias, and then
  moves the alias. When only the BM25 values (`k1`, `b`) changed, it clones the current
  generation. Otherwise it loads everything again, even when the settings are the same. During a
  full load, `index sync` holds the chunks of that definition and applies them after the rebuild
  has finished. Other definitions are synced meanwhile ([internals.md](internals.md#sync)).
- On Postgres, a rebuild only reconciles the differences in the store. The lexical df statistics
  are recounted only when they are missing, when that rebuild filled the store, or with
  `--force`, because counting takes minutes on a large corpus.
- `index build-df-stats <definition>...` recounts the df statistics without a rebuild. Use it
  after sync changed many chunks. The statistics apply to every definition on the same lexical
  store, so a store shared by several definitions is counted once. If any of the given
  definitions is not on Postgres or has no lexical store, nothing is counted and the command
  ends with an error. `df_stats` in `index show` gives the chunk count at counting time
  (`chunk_count`) and the current chunk count of the store (`store_chunks`).
- `index rebuild --force` builds from scratch with no shortcuts. OpenSearch does not clone. Use
  it when adapter code changed the structure of an index and the fingerprint stayed the same. On
  Postgres, search is blocked meanwhile.
- `beir load --no-sync` does not queue the load for sync. Use it when a rebuild follows. Until
  that rebuild, the loaded data cannot be searched.
- If an HNSW build on Postgres stops with "could not resize shared memory segment", `/dev/shm`
  is too small. A parallel build takes shared memory up to `maintenance_work_mem`, and Docker
  gives a container 64 MB by default. The `postgres` service of compose sets `shm_size: 1g`. On
  another container, set `shm_size` and recreate it, or run that one rebuild without parallel
  workers:

```bash
PGOPTIONS="-c max_parallel_maintenance_workers=0 -c maintenance_work_mem=1GB" \
  uv run sergo-search index rebuild <definition>
```

`index list` shows, per definition, the backend, the embedders, the reranker (a trailing `?`
marks an id with no row), the fingerprints `applied` and `desired`, and a `status`:

| status | Meaning |
|---|---|
| `ready` | The last rebuild built the current settings (`applied` = `desired`) |
| `needs_rebuild` | The settings changed and need a rebuild |
| `unbuilt` | Nothing has been built yet |
| `invalid` | The current settings model cannot read the row. The reason is printed below the table. Until the row is fixed, `index sync` and `index drop` stop, and a rebuild of another definition keeps the old indexes without dropping them |

## Search

`search <definition> <query>` searches with that definition and shows the top results. The
number of results follows the `top_k` of the definition, and `--top-k` overrides it.
`--document-id` and `--folder-id` can be given more than once. A folder matches only the chunks
directly under it, not those in its subfolders. With `--match any`, a chunk has to match only one
of the two conditions. `--overrides '<JSON>'` gives query_defaults for this query only, for
example `{"rerank": {"reranker": null}}` to turn rerank off.

| Column | Meaning |
|---|---|
| `score` | The reranker score when rerank is on. Otherwise the score the backend gave when it combined the signals, which cannot be compared between backends |
| `signals` | The rank of the chunk in each signal that had it among its candidates. With rerank on, `first` is the rank after the signals were combined |

## Loading a BEIR dataset

```
<dataset>/
  DATASET.json      optional. When present, the corpus and queries file names and the kind
                    are read from it
  corpus.jsonl      {"_id", "title", "text"}
  queries.jsonl     {"_id", "text"}
  qrels/<split>.tsv not read. The scorer reads it
```

BEIR documents are already short and are not split: one document is one chunk. Loading the same
chunk again overwrites only what changed. The whole load is one transaction, so an interrupted
load starts over.

| chunks column | Value |
|---|---|
| `id` | `<dataset>:<_id>` |
| `document_id` | The original `_id` |
| `folder_id` | `--folder-id`. Defaults to the directory name |
| `text` | `text`. With `--strip-html-comments`, the text without HTML comments (page markers such as `<!-- Page 3 -->`) |
| `title` | `title` (NULL when there is none) |
| `embed_text` | `title` + newline + `text` (NULL with `--no-embed-title` or when there is no title) |
| `metadata` | `{"dataset": "<dataset>", "embed_title": <bool>, "strip_html_comments": <bool>}` |
| `skip_lexical` · `skip_dense` · `skip_sparse` | true when `text` is empty or only whitespace, false otherwise |

- A document whose text is empty (a page with only a picture, in sets made from PDFs) is loaded
  but every signal skips it, as the processor output does. Search never returns it, and an API
  embedder is not sent an empty input, which it rejects with 400.
- The `id` carries the dataset name in front because a MIRACL docid is a Wikipedia article
  number. ko and en use the same values (`317339#6`), so loading both would collide on the
  primary key. `--dataset-id` changes the prefix. It defaults to the directory name.
- BEIR has no `folder_id`, so each load gets one value. Load several datasets and narrow the
  scope with `search --folder-id` to try out filters.
- The title is put in front of `embed_text` because an embedder takes a single string as input.
  The separator and the order follow an
  [AWS blog post](https://aws.amazon.com/ko/blogs/tech/ko-splade-neural-sparse-opensearch-hybrid/),
  except that nothing is stripped. The value is stored in chunks as it is. To compare a setup
  with the title against one without, load again and build the index again.
- The formats of `id` and `embed_text` do not change. Backed-up vectors are reattached by these
  values, so a change would mean embedding everything again.
- Unlike the blog post, lexical takes the title as a separate field, `title`, with its own
  weight. To reproduce the BM25 numbers of the post exactly, the title would have to be appended
  to the body.

## Running a BEIR dataset

`beir run <dataset> <definition> --out <dir>` searches every query with that definition and
writes `RUN.json` and `results.jsonl` to `<dir>`. This is the runs format the external scorer
reads. Tests pin its keys and their order.

- One run is one definition on one dataset. To compare several definitions, give each its own
  folder. A run that differs only in `--overrides` gets its own folder too.
- The definition has to be `ready`. A definition that needs a rebuild is refused, because
  RUN.json would record settings that the answering index was not built from.
- `--out` has no default. A layout that matches the `dataset` value in RUN.json is
  `runs/<kind>/<dataset>/<YYYY-MM-DD>_<name>`.
- When `<dir>` already holds results, the run is refused. A run is never edited once written. A
  new run goes to a new folder.
- While it runs, the command writes to `results.jsonl.partial` and renames the file to
  `results.jsonl` at the end. A run cut off midway is therefore never scored.
- `--top-k` is the number of results written per query and the upper bound of the scoring k. It
  defaults to the `top_k` of the definition. A given value is merged into the overrides as
  `top_k`, so `query_defaults.top_k` and `retrieval.top_k` in RUN.json agree. The command warns
  when a per-signal `fetch` or `rerank.candidates` is smaller than it.
- `--overrides '<JSON>'` gives query_defaults for this run only. Use it to turn rerank off
  (`{"rerank": {"reranker": null}}`) or to pick another reranker without creating one more
  definition. RUN.json records the merged settings and their `settings_fp`, and keeps the given
  value under `config.overrides`.
- `--limit` is for checking the connection. The scorer counts the queries that were not run as 0.

`RUN.json`:

| Key | Value |
|---|---|
| `dataset` | `kind` from DATASET.json (`retriever` when there is none) + `/` + the directory name. `--dataset-name` overrides it |
| `dataset_built_at` | `source.built_at` from DATASET.json. Left out when there is none |
| `system` | `sergo-search`. `--system` overrides it |
| `description` | `--description`. Left out when not given |
| `config` | The definition's backend, embedders and full settings with `settings_fp`, the load prefix (`chunks_dataset`) and the load options (`embed_title`, `strip_html_comments`). Also `reranker` (id, model, variant) when rerank is on, `overrides` when given, and `limit` when given |
| `retrieval` | `{"unit": "chunk", "top_k": <top_k>}` |
| `created_at` | The time the run started |
| `producer` | `sergo-search @ <git sha>`, with `-dirty` when there are uncommitted changes. Just `sergo-search` when the source is not a git checkout |

- The load options are read, right before the search, from `chunks.metadata` of the chunks
  loaded with that prefix. They are stored in chunks and cannot be told from the definition.
  When chunks loaded with different options are mixed, the values are recorded as a list. When
  no chunk was loaded with that prefix, the command warns.

One line of `results.jsonl`:

- `retrieved[].id` is the corpus `_id` (`document_id`), not the chunk id. For a chunk of another
  dataset, or a chunk that is missing from chunks because sync is behind, the chunk id is written
  as it is. Such an id is not in the dataset, so the scorer counts it as a wrong answer.
- `retrieved[].text` is the text in chunks.
- `latency_ms` covers the query embedding, the backend response and rerank.
- A failed query carries `error` and an empty `retrieved`. A failure on the very first query
  means the embedder or the backend cannot be reached, so the run stops.
- The explanation the adapter attached (per-signal ranks) goes into `extra.detail`, in rank
  order. With rerank on, it also holds the first-stage rank and score (`first_stage`).

## Recreating a database from scratch

This is for a database created for experiments with `db init --create`, not for the
application's database. No command drops only the tables. The dense store and the lexical store
refer to chunks, so dropping tables alone fails or leaves orphan rows. Drop the whole database
and create it again. Vectors that cost money to compute are exported first and reattached after
the reload by the fingerprint of their input (`embed_input_fp`).

1. For each dense store table, export `(chunk_id, embed_input_fp, vec)`. Keep the embedder rows
   (without `api_key`) and the definition rows too.
2. Drop the database (`DROP DATABASE`) and the OpenSearch indexes of that database
   (`phys-<db>-*`).
3. Run `sergo-search --db <db> db init --create`. Then run `beir load --no-sync` with the same
   `--dataset-id`, `--embed-title` and `--strip-html-comments` as before.
4. Register the embedders and create each dense store table with `dense_store.create`. Load the
   exported rows into a temporary table and insert only the rows whose `id` and `embed_input_fp`
   both match `chunks`. Take the filter columns (`document_id`, `folder_id`) from `chunks`.
5. Create the definitions and rebuild. When the log shows no "chunks to embed" line, every
   vector was reattached.
