# Settings

This document explains the keys that go into an index definition (`index_defs`), an embedder
(`embedders`) and a reranker (`rerankers`): what each key means and which values it takes. The
defaults are set in the settings models (`backends/<backend>/config.py`). To see the values a
definition actually holds, run `sergo-search index show <definition>`. The reasons behind the
defaults are in [Why these defaults](#why-these-defaults). How to use the package is in
[../README.md](../README.md).

## What goes where

The settings of a definition are split over two columns, because a change to one needs different
follow-up work than a change to the other. README "Changing settings" lists what to do after each
kind of change.

| Column | Holds | After a change |
|---|---|---|
| `index_config` | Values built into the backend index: analyzer, vector index structure, BM25 parameters, synonyms | rebuild |
| `query_defaults` | Defaults of the values used per query: weight per signal, number of candidates | Applies from the next query |

- The split follows where a value takes effect, not what it is called. BM25 `k1` and `b` decide
  scores, but they are settings of the OpenSearch index and not query arguments, so they live in
  `index_config`.
- Both JSON values are keyed by signal name: `lexical`, `dense` and `sparse`.
- The values given at creation are deep-merged over the backend defaults, and the whole result is
  stored. So give only the keys to change. An unknown key or a value out of range is rejected at
  creation.
- Changing a default in the code does not change existing definitions, because each definition
  stores all of its values. Adding a field to a settings model is different: old definitions get
  the new default when they are read, which changes their fingerprint. Removing or renaming a
  field makes old rows unreadable (see [internals.md](internals.md#fingerprints-and-status)).
- A signal is on when its `weight` is above 0. Weights are relative: only the ratio between the
  active signals matters.
- The `sparse` key is a placeholder. No code reads it yet, and a `sparse.weight` above 0 is
  rejected.

```bash
uv run sergo-search index create kw_os opensearch --dense-embedder oai_3_large --config kw_os.json
```

```json
{
  "index_config": {"lexical": {"type": "nori"}},
  "query_defaults": {"dense": {"weight": 0.5}}
}
```

## Common: signals

| Key | Value | Meaning |
|---|---|---|
| `top_k` | 1 or more | Number of results to return. The `top_k` argument of a search overrides it |
| `<signal>.weight` | 0 or more | Share of the signal when signals are combined. At 0 the query of that signal is not run |
| `<signal>.fetch` | 1 or more | Candidates taken per signal. Below `top_k`, a query can return fewer than `top_k` results. OpenSearch reads it differently (see below) |

Both backends scale the scores of each signal to 0..1 with min_max and then average them by
weight. A chunk missing from the results of a signal scores 0 for that signal, the lowest score in
a signal becomes 0.001, and when all scores of a signal are equal they become 1. These are the
rules of the OpenSearch normalization-processor.

## Common: rerank

Rerank rescores the top candidates of the combined signals with a reranker. The keys are in
`query_defaults`, so a change needs no rebuild. `overrides` can turn rerank off or pick another
reranker for a single query. Rerank runs outside the backends (in `retrieval`), so that both
backends go through the same reranker.

| Key | Value | Meaning |
|---|---|---|
| `rerank.reranker` | reranker id or null | The reranker to use (`rerankers.id`). null turns rerank off |
| `rerank.candidates` | 1 or more | How many of the combined results, from the top, are rescored |
| `rerank.input` | `title_text` or `text` | The document passed to the reranker. `title_text` is title + newline + text, or the text alone when there is no title |

```json
{"query_defaults": {"rerank": {"reranker": "bge_m3", "candidates": 50}}}
```

- The reranker score replaces the first-stage score. The two are not blended. The first-stage rank
  and score stay in `Hit.detail.first_stage`.
- No more than `candidates` results come back, so a value below `top_k` gives fewer than `top_k`
  results. Candidates are collected by the per-signal `fetch`. When `candidates` is larger than
  what was collected, only the collected ones are rescored.
- Rerank only reorders the candidates. A correct answer that the first stage did not collect
  cannot come up.
- When the reranker cannot be called, the query fails. Falling back to the first-stage order
  would make an experiment with rerank on report first-stage results.
- A definition that names a reranker with no row is rejected at creation. A definition edited
  with SQL is rejected at query time.
- A candidate that is missing from `chunks` (a deleted chunk that sync has not removed from the
  index yet) has no text to score and is left out of the results.

## OpenSearch

### index_config

| Key | Value | Meaning |
|---|---|---|
| `lexical.type` | `english` or `nori` | Which analyzer to build. Switching to another type starts from the defaults of that type |
| `lexical.stemmer` | A language of the stemmer filter | Stemmer of `english`: `porter2`, `english` (porter), `light_english` and others |
| `lexical.stopwords` | `_english_`, `_none_` or a list of words | Stopwords of `english` |
| `lexical.decompound_mode` | `none`, `discard` or `mixed` | How `nori` splits compound nouns. `mixed` keeps the original form too |
| `lexical.user_dictionary` | List of rule strings | User dictionary of `nori`. A rule is a word followed by its decomposition, as in `"세종시 세종 시"` |
| `lexical.stoptags` | List of POS tags | The parts of speech `nori` drops. A custom analyzer does not get the engine's default filter, so the list is set here |
| `lexical.similarity.k1` | 0 or more, usually 0.5 to 2.0 | How much term frequency raises the score. The larger it is, the more a repeated word adds |
| `lexical.similarity.b` | 0 to 1 | Document length correction. 0 ignores length and 1 corrects for it fully |
| `lexical.synonyms` | List of rules in Solr format | `"노트북, 랩탑"` is two-way and `"랩탑 => 노트북"` is one-way |
| `dense.method` | `hnsw` | The method of the knn_vector field |
| `dense.engine` | `lucene` | The knn engine. `ef_search` is sent with each query, which is how lucene takes it |
| `dense.space` | `cosine`, `l2` or `ip` | Distance function. When the embedder returns normalized vectors, cosine and ip rank the same |

- The index analyzer and the search analyzer use the same tokenizer and filters. The search
  analyzer only adds the synonyms.
- `english` applies, after the standard tokenizer, possessive removal, lowercasing, stopword
  removal and stemming, in that order. The order is that of the engine's english analyzer.
- HNSW `m` and `ef_construction` are left at the engine defaults. The vector dimension follows the
  `dim` of the embedder.
- `nori` needs the `analysis-nori` plugin on the cluster. The `opensearch` service of the root
  `compose.yaml` runs the official image without plugins, so point it at an image that has the
  plugin before you create a `nori` definition.
- `similarity` and `synonyms` sit at the same level as `type`. Changing `type` alone starts from
  the defaults of the new type, so repeat the BM25 values next to it to keep them.
- Synonyms apply to the search analyzer only, so the indexed tokens do not change.
- A change takes effect with a rebuild. Similarity and analyzers cannot be changed on an open
  index, so a rebuild prepares a new generation on the side and then moves the alias. When only
  `similarity` changed, the current generation is cloned and no document is loaded again. When
  any other key changed, everything is loaded again.

### query_defaults

| Key | Value | Meaning |
|---|---|---|
| `lexical.title_weight` | 0 or more | Weight of the title field. 0 removes the title from the query. With `combined_fields` only 0 or a value of 1 and above is accepted |
| `lexical.query` | `best_fields`, `most_fields`, `cross_fields` or `combined_fields` | How title and body are searched together |
| `dense.ef_search` | 1 or more, or null | HNSW search width. null uses the engine default. Below `fetch`, the candidates cannot be filled up to `fetch` |

- The hybrid query and a search pipeline combine the signal scores.
- `fetch` is not applied to each signal separately. A hybrid query has one candidate depth
  (`pagination_depth`), so the largest `fetch` among the active signals is used for all of them.
  dense also uses its own `fetch` as the `k` of knn. With lexical `fetch=1` and dense `fetch=100`,
  lexical still brings up to 100 candidates. The same values as on Postgres can therefore give a
  different number of candidates.
- The result is the whole union of the sub-query candidates, as on Postgres. Cutting to `top_k`
  is done by retrieval. For the per-signal ranks (`Hit.detail.ranks`), each sub-query is named
  after its signal (`_name`) and the ranks are counted from the sub-query scores the engine
  returns with each hit. It is still a single request.
- `combined_fields` counts tf, length and IDF as if title and body were one field (BM25F).
  `best_fields` uses only the higher of the two field scores, so words matched across the two
  fields do not add up. `most_fields` scores each field on its own, so a document that matches
  only in a short title gets an inflated score.
- With `best_fields`, `title_weight` is the boost used when the higher field score is picked.
  Raising it lets a document that matches a little, and only in the title, push out documents
  whose body matches. With `combined_fields` it is a weight multiplied into the title tf.

## Postgres

### index_config

| Key | Value | Meaning |
|---|---|---|
| `lexical.config` | Name of a text search config: `simple`, `english` and so on | The config passed to `to_tsvector`. Only a lowercase identifier is accepted |
| `lexical.analyzer` | Analyzer settings or null | When set, the app splits the text into morphemes and stores them in the lexical store. Given only `{"name": "kiwi"}`, the other keys are filled with the defaults of that analyzer and the installed version |
| `lexical.analyzer.name` | `kiwi` | The analyzer module |
| `lexical.analyzer.version` | Version of that analyzer | When it differs from the installed version, filling the lexical store and searching both stop |
| `lexical.analyzer.model_type` | `cong`, `knlm`, `sbg` and others | Language model of `kiwi` |
| `lexical.analyzer.pos` | List of POS tags | The parts of speech `kiwi` keeps (Sejong tags). Tags are compared by the part before `-` (`VV-I` counts as `VV`) |
| `dense.space` | `cosine`, `l2` or `ip` | Decides the pgvector operator class and the distance operator of the query |
| `dense.m` | 2 to 100 | Number of HNSW neighbors. A larger value raises recall, memory use and build time |
| `dense.ef_construction` | 4 to 1000, at least `2 × m` | Search width during the build |

- `english` stems English words and removes stopwords. Hangul tokens are left as they are.
- Postgres has no Korean parser, so the app splits Korean text with an analyzer. The morphemes it
  keeps go through `to_tsvector` with `config`, so with `english` the English words mixed into
  the text are stemmed as well. Without an analyzer, `simple` keeps whole word forms with their
  particles attached. That setup serves as a baseline.
- Each fingerprint of the `lexical` settings has one lexical store `chunk_lexical_<fp>` with a GIN
  index. Definitions with the same settings share it. The store also copies the filter columns
  (`document_id`, `folder_id`) and filters on them.
- There is one HNSW index per combination of dense store and `dense` settings. Definitions with
  the same embedder and the same `dense` settings share it. A second definition with the same
  embedder and different `dense` settings gives the store two HNSW indexes, and the planner
  decides which one a query uses. Creation warns about this.
- Upgrading the analyzer stops the old definitions. Create a new definition for the new version
  and compare the two. This is why the `kiwi` extra pins the kiwipiepy version.
- There are no BM25 parameters. Synonyms and dictionaries are set at deployment time, through the
  text search config.

### query_defaults

| Key | Value | Meaning |
|---|---|---|
| `lexical.scoring` | `ts_rank` or `bm25` | How the lexical candidates are scored. `ts_rank` counts matches and divides by the length, with no IDF. `bm25` is Okapi BM25 |
| `lexical.k1` | 0 to 3 | BM25 term frequency saturation. Used only with `bm25` |
| `lexical.b` | 0 to 1 | BM25 length normalization: 0 ignores length and 1 corrects for it fully. Used only with `bm25` |
| `lexical.title_weight` | 0 or more | Ratio of title to body. 0 removes the title from the score |
| `lexical.normalization` | 0 to 63 | ts_rank normalization bitmask. 1 divides the score by `1 + log(document length)`. Used only with `ts_rank` |
| `lexical.operator` | `or`, `and` or null | Operator that joins the query lexemes. null means `and` for `simple` without an analyzer, and `or` otherwise |
| `lexical.aux_weight` | 0 to 1 | Weight of a match on an aux token, relative to main. Applies only to analyzers that emit aux tokens |
| `lexical.max_df` | Above 0 up to 1, or null | Limit as a ratio of all chunks, for collecting the OR candidates. The smaller of it and `max_df_docs` applies; null leaves `max_df_docs` alone |
| `lexical.max_df_docs` | 1 or more | Morphemes found in more chunks than this are left out when the OR candidates are collected. The score still uses the whole query (with `bm25`, those morphemes are added for the best 1,000 candidates). Nothing is left out under a filter whose scope holds no more chunks than this |
| `dense.ef_search` | 1 to 1000 | `hnsw.ef_search` (the range is pgvector's). Set with `SET LOCAL`, for the query transaction only |

- `title_weight` is turned into the weight array of ts_rank (0..1), with the larger of title and
  body set to 1. The same number means something different from `title_weight` on OpenSearch.
- With `bm25`, each query morpheme a chunk holds adds
  `idf × tf × (k1 + 1) / (tf + k1 × (1 − b + b × len / avglen))`, with
  `idf = ln(1 + (N − df + 0.5) / (df + 0.5))` from the df statistics. tf is the number of
  positions of the morpheme in the chunk, each counted with the weight of its label, so
  `title_weight` and `aux_weight` apply as they do for ts_rank (it is `ts_rank_cd` of that
  morpheme alone). len is the number of distinct lexemes of the chunk and avglen its average over
  the store, from the df statistics. The candidates and the limits on common morphemes are the
  same as with `ts_rank`.
- df is read from a statistics table next to the lexical store (`lexical_df_<fp>`). sync does
  not update it, and a rebuild recounts only when the statistics are missing or when it filled
  the store. After sync changed many chunks, recount with `index build-df-stats`.
- The limits on common morphemes keep latency bounded on a large corpus. The single most common
  morpheme decides nearly all of the OR candidates, and ts_rank reads the tsv of every candidate
  from the heap. When every query morpheme is over the limit, the one with the smallest df is
  kept. The limits apply to OR queries only: with `and`, lexical leaves nothing out.
- Under a filter whose scope is within the limit, no morpheme is left out. The candidates cannot
  outnumber the scope, so latency stays bounded, and leaving morphemes out would often give an
  empty result because the remaining rare ones may not occur in the scope. The scope is counted
  only up to the limit plus one. A larger scope is handled as if there were no filter.

## Embedder

An embedder is one row of the `embedders` table. Its columns split into "what comes out" and "how
to call it", and only the first group goes into the fingerprint, which names the dense store
table. Register one with `sergo-search embedder add`.

| Column | Meaning | After a change |
|---|---|---|
| `id` | Alias. Index definitions refer to the embedder by this value | |
| `provider_model` | Model name. For `tei` it is the name the server reports, checked against the server before use. For `openai` it is the name sent in the request, checked against the `/models` list | New dense store, embed again |
| `variant` | Tells apart vectors that differ for the same model (fp16, int8 and so on) | New dense store, embed again |
| `kind` | `dense` or `sparse` | New dense store, embed again |
| `dim` | Vector dimension. null for sparse | New dense store, embed again |
| `passage_prefix` | String put in front of a document before embedding. `"passage: "` for e5 | New dense store, embed again |
| `query_prefix` | String put in front of a query before embedding. `"query: "` for e5 | Applies from the next query |
| `api` | How the server is called: `tei` or `openai` (OpenAI-compatible `/embeddings`) | Nothing |
| `endpoint` | Server address. For `openai`, everything before `/embeddings` (for example `.../v1`) | Nothing |
| `api_key` | The key for `openai`, or a reference to it. Sent as `Authorization: Bearer`, and no header is sent when it is empty. `Runtime.resolve_key` resolves a reference right before the call. Without a resolver the value is sent as it is. `tei` sends no key | Nothing |
| `batch_size` | Documents per request (default 8) | Nothing |

- `batch_size` cannot exceed the `max_client_batch_size` of a TEI server. This is checked before
  the server is used. When query embedding uses the same server, a query waits for the one
  request in flight, so keep the value small on a CPU server. A remote API can take a large one.
- The number of concurrent requests is fixed per api: 1 for `tei` and 16 for `openai`. `openai`
  sends a request again on 429, 5xx and connection errors. It waits as long as the server's
  `Retry-After` says (seconds or an HTTP-date), and otherwise 1, 2, 4 ... seconds.
- The OpenAI API rejects input over 8191 tokens, so `openai` truncates input before sending
  (tiktoken `cl100k_base`).
- When `dim` is above 2000, the dense store uses `halfvec` in place of `vector`, because pgvector
  HNSW takes at most 2000 dimensions for `vector` and 4000 for `halfvec`. OpenSearch is loaded
  with the stored values as they are. Without pgvector the column is `real[]` whatever the
  dimension (README "Install").
- Two ids that serve the same model from different places have the same fingerprint and share a
  dense store. When the precision differs and so do the vectors, tell them apart with `variant`.
- Embedding again fills a new dense store, and the old one stays. It is not dropped automatically,
  because its vectors cost money to compute. Check the model in the table COMMENT and drop the
  table yourself, or call `dense_store.drop_unused`.

## Reranker

A reranker is one row of the `rerankers` table. As with an embedder, the columns split into "what
comes out" and "how to call it", and only the first group goes into `settings_fp` and RUN.json.
A reranker stores nothing, so no column change needs a rebuild. Register one with
`sergo-search reranker add`.

| Column | Meaning |
|---|---|
| `id` | Alias. `query_defaults.rerank.reranker` of a definition points to this value |
| `provider_model` | For `tei`, the model name the server reports, checked against the server before use. For `cohere`, the name sent in the request |
| `variant` | Tells apart scores that differ for the same model (fp16, int8 and so on) |
| `api` | How the server is called: `tei` (`/rerank`) or `cohere` (Cohere-compatible `/rerank`) |
| `endpoint` | Server address. For `cohere`, everything before `/rerank` (for example `https://api.cohere.com/v2`, or `http://host:8000/v1` for vLLM) |
| `api_key` | The key for `cohere`, or a reference to it, handled as for an embedder. Sent as `Authorization: Bearer`, and no header is sent when it is empty. `tei` sends no key |
| `batch_size` | Candidates per request (default 32) |

- When there are more candidates than `batch_size`, they are sent in several requests. Both apis
  score each query and document pair on its own, so scores from different requests are
  comparable. When one request fails, the remaining requests of that query are not sent.
- `tei` on a CPU server takes close to one second per candidate, and one request times out after
  60 seconds. So do not set a large `batch_size` on CPU
  (see [Why these defaults](#why-these-defaults)).
- `tei` stops before the first query when `batch_size` exceeds the server's
  `max_client_batch_size`, and also when the server serves an embedding model and not a reranker.
  It sends one request at a time.
- `cohere` does not check the model against a model list, because the list API differs from
  server to server. It sends a request with one document to see that the server accepts the
  model. It sends up to 4 requests at once, and on 429, 5xx and connection errors it sends a
  request again by the same rules as the `openai` embedder.
- When input is over the model limit, `tei` truncates it and scores what is left. The limit
  applies to the query and the document together, so the tail of a long chunk may not count
  toward the score. With `cohere` the behavior depends on the server. If the server rejects such
  input, the query fails.

## Why these defaults

Scores are nDCG@10 on MIRACL. "Full MIRACL-en" is the whole English corpus (32.9M passages, 799
dev queries). The 10k and 100k sets are samples around the judged passages and score higher.

- OpenSearch BM25 `k1` 1.2 and `b` 0.75: the engine defaults. Anserini and Pyserini use 0.9 and
  0.4, which score higher on short passages: on full MIRACL-en (Wikipedia paragraphs) they raise
  nDCG@10 from 0.221 to 0.283 and Recall@100 from 0.666 to 0.737 (with `best_fields`). On pages
  and chunks of documents, which is what gets indexed here, the engine defaults score higher. On
  the five public English sets of ViDoRe V3 (12,969 PDF pages) the mean page nDCG@10 is 0.536
  against 0.516 with one page per document and 0.537 against 0.529 with 512-token chunks, and no
  set scores lower. With `nori` on MIRACL-ko 100k both settings score 0.578.
- OpenSearch `lexical.query` `combined_fields`: queried directly on full MIRACL-en, `best_fields`
  scores 0.291, `most_fields` 0.326 and `combined_fields` 0.354, level with Anserini BM25 (0.351).
  A field that merges title and body scores the same (0.352) but needs a reindex and a 20% larger
  index.
- `title_weight` 1.0 and Postgres `normalization` 1: a heavier title lets chunks that match only
  in the title push out chunks whose body matches. On MIRACL-ko 10k, 3.0 against 1.0 scores 0.478
  against 0.651 on OpenSearch (`best_fields`) and 0.518 against 0.595 on Postgres with `kiwi`.
  Normalization 1 pushes down long chunks full of common morphemes: 0.612 on Postgres.
- Postgres `lexical.operator`: ANDing stems or morphemes keeps only the chunks that hold all of
  them. On MIRACL-en 10k `or` scores 0.598 and `and` 0.322, with no result for 238 of 799 queries.
  Raw `simple` tokens are the exception: ORing word forms that keep their particles turns the
  common ones into noise (MIRACL-ko 10k hybrid with RRF and `title_weight` 3: `and` 0.743, `or`
  0.579).
- Postgres `lexical.scoring` `bm25`: ts_rank has no IDF, so a chunk that matches only common
  morphemes scores like one that matches a rare one, and its length normalization lifts very
  short chunks. An idf signal used to make up for part of that (lexical 0.5 and idf 0.5 were the
  defaults before bm25), but two lists that each hold part of BM25 do not add up to it. On
  MIRACL-en, ts_rank + idf scored 0.570 at 100k passages and 0.393 at 3M, and BM25 with `k1` 0.9
  and `b` 0.4 0.630 and 0.521 (OpenSearch with the same values 0.601 and 0.511), with p50 falling
  from 35 to 25 ms and from 418 to 240 ms. With the defaults below BM25 scores 0.611 and 0.463.
  On our Korean sets with `kiwi` it scored 0.605 against 0.559 (MIRACL-ko 100k), 0.651 against
  0.625 (kangwonland, 512-token chunks) and 0.219 against 0.196 (korfinvdr). Adding idf to bm25
  scored lower on every set and ran slower, so the signal was removed. The analyzer was not the
  cause: `unaccent` changed nothing and `simple` (no stemming) scored lower.
- Postgres `k1` 1.2 and `b` 0.75, the same as the OpenSearch definitions: what gets indexed here
  is chunks of documents, where OpenSearch scored higher with these values on ViDoRe (above), and
  with both backends on the same values a switch or a Compare changes the engine, not the
  parameters. On our Korean sets of 512-token chunks the two settings are within 0.005
  (kangwonland 0.646 against 0.651 with 0.9 and 0.4, korfinvdr 0.223 against 0.219). Short
  passages score higher with 0.9 and 0.4: MIRACL-en 0.630 against 0.611 at 100k and 0.524
  against 0.463 at 3M, MIRACL-ko 0.605 against 0.589. Set them per definition for such a
  corpus.
- Postgres `lexical.max_df` 0.2: bm25 reads the morphemes under the limit through the GIN index
  in a first pass and adds the others for the best 1,000 chunks in a second (search.py). On a
  small corpus of long chunks no morpheme reaches 50,000 chunks, so without a ratio every
  candidate is tested for every morpheme: korfinvdr (21k chunks of 512 tokens) took 444 ms at
  p50, against 98 ms with the ratio and the same nDCG@10. On MIRACL-en 3M the second pass costs a
  little Recall@100 (0.903 against 0.926 in one pass) when 100 results are asked for. Leaving the
  common morphemes out of the score instead of adding them back lost 0.09 nDCG@10 on MIRACL-en 3M.
  The idf signal had the same 0.2, where it cut latency on our Korean sets and 0.1 lost quality.
- `max_df_docs` 50,000: scoring reads the tsv of every OR candidate from the heap, and on full
  MIRACL-en a query with `french` (df 539,725) took over 30 s with ts_rank. A ratio alone loosens
  as the corpus grows (0.2 of 32.9M is 6.6M), hence the count. With it, p50 fell to 3.5 s and the
  score stayed at 0.212 on 100 sampled queries (20,000 gave 0.202 and 160,000 gave 0.207), with
  ts_rank + idf, before bm25.
- min_max fusion on Postgres: it is what the OpenSearch search pipeline does, so the backends
  compare on equal terms. Against RRF it scores 0.755 against 0.736 on MIRACL-ko 10k hybrid and
  0.560 against 0.566 on MIRACL-ko 100k lexical + idf (before bm25), so neither is clearly
  better.
- Lexical store, not an expression index on `chunks`: a GIN index does not hold the tsvector
  values, so ts_rank would analyze the text of every matched chunk again. On MIRACL-en 100k an OR
  query takes 590 ms (p50) with an expression index and 7.6 ms with the store.
- Dense store `toast_tuple_target` 8160: keeps the vectors in the heap. At the Postgres default a
  3072-dimension halfvec moves to TOAST. The planner costs a seq scan from the heap alone and can
  then pick it over HNSW: 205 ms against 3 ms on 30,000 rows at `ef_search` 100.
- Reranker `batch_size` on CPU: TEI on CPU takes about 0.9 s per candidate (bge-reranker-v2-m3,
  30 candidates in 27.9 s), and a request times out after 60 s.
