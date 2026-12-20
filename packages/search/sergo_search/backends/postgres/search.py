"""Postgres search: one SQL statement per signal, fused inside this module.

lexical reads the lexical store, and dense reads the dense store. Fusion is min_max, the
same as the search pipeline of OpenSearch, so that the two backends can be compared on equal
terms.

The query text is normalized with the same text search config that filled the store. With an
analyzer, it is first split by that same analyzer. lexical.operator selects the operator that
joins the lexemes. ANDing a query that was split into small morphemes keeps only the chunks
that contain every morpheme, and recall drops sharply. On the other hand, ORing simple tokens
that still carry their particles turns common word forms into noise. So when operator is
omitted, it is and for simple without an analyzer, and or otherwise.

lexical scores its candidates with Okapi BM25 (scoring bm25, _bm25_sql), or with ts_rank, which
has no IDF: a chunk that matches only common morphemes scores about the same as a chunk that
matches a rare one. An idf signal used to make up for that as a second list. Two lists that each
hold part of BM25 did not add up to it (0.06 to 0.13 nDCG@10 below BM25 on MIRACL-en, 100k to 3M
passages), so it was removed.

lexical leaves common morphemes out when it collects candidates (max_df, max_df_docs). The
single most common morpheme decides nearly all of the OR candidates, and scoring every candidate
reads its tsv, so on a large corpus one query took tens of seconds. The score still uses the
whole query.

Filters (Query.filters) add the same condition to the WHERE of every signal. Both stores keep a
copy of the filter columns and filter on them: the lexical store so that the planner can read
the scope first, and the dense store because filtering after HNSW picked the top-k leaves too
few results.

With a filter whose scope holds no more chunks than the df limit of the signal, common
morphemes are not left out. The candidates cannot outnumber the scope, so the same limit holds
as when they are left out. Leaving them out would instead often give an empty result, because
the remaining rare morphemes may not occur in the scope. A scope larger than the limit is
handled as if there were no filter.
"""

import logging
from typing import NamedTuple

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from sergo_search import dense_store
from sergo_search.backends.postgres import df_stats, lexical_store
from sergo_search.backends.postgres.config import (
    DenseQuery,
    Lexical,
    LexicalQuery,
    QueryDefaults,
)
from sergo_search.errors import NotBuilt
from sergo_search.models import Hit, IndexDef, Query
from sergo_search.pgsql import vector_literal
from sergo_search.runtime import Runtime

log = logging.getLogger(__name__)

# Lowest score of each signal in min_max. Same as the constant of the OpenSearch
# normalization-processor
MIN_SCORE = 0.001

# Distance operator, and the expression that turns the distance into a "higher is better" score
_DIST = {
    "cosine": ("<=>", "1 - ({d})"),
    "l2": ("<->", "-({d})"),
    "ip": ("<#>", "-({d})"),
}

# operator value → tsquery operator
_OR, _AND = "|", "&"
_OPERATORS = {"or": _OR, "and": _AND}

# Expression that turns lexeme x into a tsquery literal. Quotes and backslashes are doubled, as
# tsquery syntax requires
_LEXEME = r"'''' || replace(replace(x, '\', '\\'), '''', '''''') || ''''"

# df of a query lexeme, read from the df statistics joined as f. A lexeme that is missing from
# the statistics counts as rare (df_stats.py gives the reason)
_DF = "coalesce(f.df, 0)"

# Order of chunk_id for breaking ties. With the default collation of the DB (en_US.utf8 and the
# like) the tie order differs from DB to DB and from the string order of Python (en_US.utf8
# skips Hangul when it compares). Byte order is the same on every DB and matches Python
_TIE = 'COLLATE "C"'


def rank_weights(title_weight: float, aux_weight: float) -> str:
    """Builds the weight array {D,C,B,A} for ts_rank.

    The labels follow lexical_store.WEIGHT_LABELS (body main D, body aux C, title aux B, title
    main A). ts_rank rejects values above 1, so the larger of title and body is set to 1 and
    the other keeps the ratio. aux is the main weight of the same field times aux_weight. A
    title_weight of 0 removes the title from the score.
    """
    if not title_weight:
        title, body = 0.0, 1.0
    elif title_weight >= 1:
        title, body = 1.0, 1.0 / title_weight
    else:
        title, body = title_weight, 1.0
    weights = (body, body * aux_weight, title * aux_weight, title)
    return "{" + ",".join(str(round(w, 6)) for w in weights) + "}"


def _ts_rank(lexical_cfg: LexicalQuery) -> str:
    """Returns the ts_rank expression that scores s.tsv against the tsquery q."""
    weights = rank_weights(lexical_cfg.title_weight, lexical_cfg.aux_weight)
    return f"ts_rank('{weights}'::float4[], s.tsv, q, {lexical_cfg.normalization})"


def _operator(cfg: LexicalQuery, lex: Lexical) -> str:
    """Returns the tsquery operator that joins the query lexemes."""
    # and only when raw word forms, with their particles attached, are used as tokens. The
    # module docstring gives the reason
    raw = lex.analyzer is None and lex.config == "simple"
    return _OPERATORS[cfg.operator or ("and" if raw else "or")]


def _filters(q: Query, alias: str) -> tuple[list[str], dict]:
    """Converts Filters to a list of WHERE conditions and their bind values.

    The caller joins the list with AND. So for match = any a single condition joined with OR
    is returned.
    """
    cols = q.filters.columns()
    conds = [f"{alias}.{c} = ANY(:filter_{c})" for c in cols]
    if q.filters.match == "any" and len(conds) > 1:
        conds = [f"({' OR '.join(conds)})"]
    return conds, {f"filter_{c}": v for c, v in cols.items()}


def _max_df(max_df_docs: int, ratio: float | None, n: int) -> float:
    """Returns the df limit of a morpheme for collecting candidates.

    It is the smaller of max_df_docs and max_df × N.
    """
    return float(max_df_docs) if ratio is None else min(float(max_df_docs), ratio * n)


async def _scope_is_narrow(
    conn: AsyncConnection, store: str, conds: list[str], params: dict, limit: float
) -> bool:
    """Returns True if there is a filter (conds) and its scope holds at most limit chunks.

    Counting stops at limit + 1, so the cost is bounded by limit even for a large scope.
    """
    if not conds:
        return False
    found = await conn.scalar(
        text(
            f"SELECT count(*) FROM (SELECT 1 FROM {store} s WHERE {' AND '.join(conds)} "
            "LIMIT :cap) t"
        ),
        {**params, "cap": int(limit) + 1},
    )
    return found <= limit


class _DfLimit(NamedTuple):
    """The df limit of one signal for one query."""

    # Chunk count of the corpus when the df statistics were counted (the N of IDF)
    corpus_size: int
    # A morpheme found in more chunks than this is common
    max_df: float
    # False under a filter with a narrow scope: nothing is left out (see the module docstring)
    applies: bool


async def _df_limit(
    conn: AsyncConnection,
    lex: Lexical,
    cfg: LexicalQuery,
    conds: list[str],
    filter_params: dict,
) -> _DfLimit:
    """Works out the df limit of a signal and whether it applies under the filter of the query."""
    n = await df_stats.corpus_size(conn, lex)
    max_df = _max_df(cfg.max_df_docs, cfg.max_df, n)
    store = lexical_store.table_name(lex)
    narrow = await _scope_is_narrow(conn, store, conds, filter_params, max_df)
    return _DfLimit(corpus_size=n, max_df=max_df, applies=not narrow)


def _kept_condition(df: str, min_df: str) -> str:
    """Builds the condition that keeps a morpheme when common morphemes are left out.

    df and min_df are the SQL expressions for the df of the morpheme and for the smallest df
    among the query morphemes. The morpheme with the smallest df is kept even over the limit,
    so the candidates are not empty when every morpheme is over the limit.
    """
    return f"{df} <= :max_df OR {df} = {min_df}"


def _lexemes(ts_config: str) -> str:
    """Builds the FROM item that yields the lexemes of the query text, one per row, as x.

    The query text is normalized with the same to_tsvector as the documents.
    """
    return f"unnest(tsvector_to_array(to_tsvector('{ts_config}', :text))) x"


def _query(ts_config: str, op: str) -> str:
    """Builds the tsquery of the query lexemes joined by op, in a form that goes into FROM.

    In FROM it becomes the column q. The lexemes are cast directly and are not passed to
    to_tsquery: normalizing twice can cut a lexeme a second time under a stemming config such
    as english. With no lexemes q is NULL and matches nothing.
    """
    return (
        f"(SELECT CAST(string_agg({_LEXEME}, ' {op} ') AS tsquery) "
        f"FROM {_lexemes(ts_config)}) AS query(q)"
    )


def _pruned_query(lex: Lexical) -> str:
    """Builds the FROM item with two ORed tsqueries: q for the score, cand for the candidates.

    q holds every query lexeme. cand leaves out the common ones (_kept_condition).
    """
    return (
        "(SELECT CAST(string_agg(lit, ' | ') AS tsquery) AS q, "
        f"CAST(string_agg(lit, ' | ') FILTER (WHERE {_kept_condition('df', 'min_df')}) AS tsquery) "
        f"AS cand FROM (SELECT {_LEXEME} AS lit, {_DF} AS df, "
        f"min({_DF}) OVER () AS min_df "
        f"FROM {_lexemes(lex.config)} "
        f"LEFT JOIN {df_stats.table_name(lex)} f ON f.lexeme = x) t) AS query"
    )


def _lexical_sql(lex: Lexical, cfg: LexicalQuery, op: str, conds: list[str], *, prune: bool) -> str:
    """Builds the statement of the lexical signal: candidates ordered by ts_rank.

    With prune, common morphemes are left out of the candidates. The score uses the whole
    query either way.
    """
    if prune:
        source, candidates = _pruned_query(lex), "cand"
    else:
        source, candidates = _query(lex.config, op), "q"
    return (
        f"SELECT s.chunk_id AS id, {_ts_rank(cfg)} "
        f"AS score FROM {lexical_store.table_name(lex)} s, {source} "
        f"WHERE {' AND '.join([f's.tsv @@ {candidates}', *conds])} "
        f"ORDER BY score DESC, s.chunk_id {_TIE} LIMIT :fetch"
    )


# Chunks that the first pass of BM25 hands on to the full score (_bm25_sql). Large enough that
# the full ranking of fetch chunks does not change on our sets, small enough to stay cheap
BM25_POOL = 1000


def _bm25_sql(lex: Lexical, cfg: LexicalQuery, op: str, conds: list[str], *, prune: bool) -> str:
    """Builds the statement of the lexical signal under bm25 scoring.

    The candidates are those of _lexical_sql. Each query lexeme that a candidate holds adds

        idf × tf × (k1 + 1) / (tf + k1 × (1 − b + b × length(tsv) / avglen))

    idf is ln(1 + (N − df + 0.5) / (df + 0.5)) from the df statistics. tf is ts_rank_cd of that
    lexeme alone with normalization 0: for a one-lexeme query that is the number of its positions,
    each counted with the weight of its label, so title_weight and aux_weight work as they do
    for ts_rank. length(tsv) is the number of distinct lexemes and avglen its corpus average
    (df_stats.length_stats). Both stay inside Postgres functions: unnesting the tsvector to count
    positions gave the same ranking at four to five times the latency on MIRACL-en 100k.

    With prune, the score takes two passes. The first reads, through the GIN index, the chunks
    that hold a morpheme under the df limit (the pruned candidates) and scores them with those
    morphemes only. It keeps the best BM25_POOL. The second adds, for those alone, the terms of
    the morphemes over the limit, so their scores are full BM25. A common morpheme is in nearly every candidate, so testing each candidate for each
    morpheme cost more than the rest of the query on long chunks (korfinvdr, 21k chunks of 512
    tokens, p50 444 ms). Leaving common morphemes out of the score instead lost up to 0.09
    nDCG@10 on MIRACL-en 3M, where words like "born" are over the limit and carry the question.
    Without prune (a narrow filter scope, or and), one pass scores the candidates in full.

    A pair whose tf is 0 (a title-only match with title_weight 0) is left out, so that k1 = 0
    does not divide 0 by 0. The CTEs are MATERIALIZED: inlined, the planner looked up the df of
    each term and computed ts_rank_cd three times for every candidate and term.
    """
    store = lexical_store.table_name(lex)
    weights = rank_weights(cfg.title_weight, cfg.aux_weight)
    kept = _kept_condition("df", "min_df") if prune else "TRUE"
    terms = (
        f"terms AS MATERIALIZED (SELECT tq, idf, {kept} AS kept FROM ("
        f"SELECT CAST({_LEXEME} AS tsquery) AS tq, {_DF} AS df, min({_DF}) OVER () AS min_df, "
        f"ln(1 + (:n - {_DF} + 0.5) / ({_DF} + 0.5))::float8 AS idf "
        f"FROM {_lexemes(lex.config)} LEFT JOIN {df_stats.table_name(lex)} f ON f.lexeme = x) t)"
    )

    def pairs(name: str, rows: str, on: str, where: list[str], *, tid: bool = False) -> str:
        """One row per chunk and query term it holds, with what the BM25 term score needs.

        With tid, the row's ctid comes along so the second pass reads the pool back without the
        primary key: chunk ids are long strings under the database collation, and a key lookup took
        about 90 µs per chunk on a store of Korean file names (a Tid Scan takes about 1 µs).
        """
        clause = f" WHERE {' AND '.join(where)}" if where else ""
        return (
            f"{name} AS MATERIALIZED (SELECT s.chunk_id, {'s.ctid' if tid else 'NULL'} AS tid, "
            "t.idf, length(s.tsv) AS len, "
            f"ts_rank_cd('{weights}'::float4[], s.tsv, t.tq, 0)::float8 AS tf "
            f"FROM {rows} JOIN terms t ON {on}{clause})"
        )

    score = "sum(idf * tf * (:k1 + 1) / (tf + :k1 * (1 - :b + :b * len / :avglen)))"
    final = f"ORDER BY score DESC, chunk_id {_TIE} LIMIT :fetch"
    if prune:
        pool = (
            f"pool AS MATERIALIZED (SELECT chunk_id, tid, {score} AS score FROM first_pairs "
            f"WHERE tf > 0 GROUP BY chunk_id, tid ORDER BY score DESC, chunk_id {_TIE} "
            "LIMIT :pool)"
        )
        # Only the morphemes over the limit, and only when there are any
        rest = pairs(
            "rest_pairs",
            f"pool p JOIN {store} s ON s.ctid = p.tid",
            "NOT t.kept AND s.tsv @@ t.tq",
            ["EXISTS (SELECT 1 FROM terms WHERE NOT kept)"],
        )
        ctes = [
            terms,
            pairs("first_pairs", f"{store} s", "t.kept AND s.tsv @@ t.tq", conds, tid=True),
            pool,
            rest,
            (
                f"rest AS (SELECT chunk_id, {score} AS score FROM rest_pairs WHERE tf > 0 "
                "GROUP BY chunk_id)"
            ),
        ]
        body = (
            "SELECT p.chunk_id AS id, p.score + coalesce(r.score, 0) AS score "
            f"FROM pool p LEFT JOIN rest r USING (chunk_id) {final}"
        )
    else:
        cand = (
            f"cand AS (SELECT s.chunk_id, s.tsv FROM {store} s, {_query(lex.config, op)} "
            f"WHERE {' AND '.join(['s.tsv @@ q', *conds])})"
        )
        ctes = [terms, cand, pairs("matches", "cand s", "s.tsv @@ t.tq", [])]
        body = (
            f"SELECT chunk_id AS id, {score} AS score FROM matches WHERE tf > 0 "
            f"GROUP BY chunk_id {final}"
        )
    return f"WITH {', '.join(ctes)} {body}"


async def _lexical(
    conn: AsyncConnection, d: IndexDef, q: Query, query_text: str, cfg: LexicalQuery
) -> list[Hit]:
    """Orders the chunks that match the query lexemes by ts_rank or BM25 (cfg.scoring)."""
    lex = d.index_config.lexical
    op = _operator(cfg, lex)
    conds, filter_params = _filters(q, "s")
    params = {"text": query_text, "fetch": cfg.fetch, **filter_params}
    prune = False
    # Only for OR. AND takes only the chunks with every morpheme as candidates, so leaving out
    # common morphemes would change the meaning of the query
    if op == _OR:
        limit = await _df_limit(conn, lex, cfg, conds, filter_params)
        params["max_df"] = limit.max_df
        prune = limit.applies
    if cfg.scoring == "bm25":
        n, avglen = await df_stats.length_stats(conn, lex)
        params |= {
            "n": n,
            "avglen": avglen,
            "k1": cfg.k1,
            "b": cfg.b,
            "pool": max(BM25_POOL, cfg.fetch),
        }
        statement = _bm25_sql(lex, cfg, op, conds, prune=prune)
    else:
        statement = _lexical_sql(lex, cfg, op, conds, prune=prune)
    rows = await conn.execute(text(statement), params)
    return [Hit(r.id, float(r.score)) for r in rows]


async def _dense(conn: AsyncConnection, d: IndexDef, q: Query, cfg: DenseQuery) -> list[Hit]:
    """Orders the nearest vectors of the dense store by their distance to the query vector."""
    e = d.dense_embedder
    store = dense_store.table_name(e)
    op, to_score = _DIST[d.index_config.dense.space]
    # The cast has to be to the type of the store for the HNSW index to be used
    distance = f"vec {op} CAST(:q AS {dense_store.vector_type(e)})"
    # SET LOCAL applies to this transaction only
    await conn.execute(text(f"SET LOCAL hnsw.ef_search = {cfg.ef_search}"))
    conds, filter_params = _filters(q, "v")
    if conds:
        # With a filter, the HNSW index filters after it scanned ef_search entries, so it
        # cannot return fetch rows. An iterative scan keeps scanning when it is short
        # (pgvector 0.8+). relaxed_order can return rows slightly out of order, so they are
        # sorted again below
        await conn.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
    where = f"WHERE {' AND '.join(conds)} " if conds else ""
    rows = await conn.execute(
        text(
            f"SELECT v.chunk_id, {to_score.format(d=distance)} AS score FROM {store} v "
            f"{where}ORDER BY {distance} LIMIT :fetch"
        ),
        {"q": vector_literal(q.vector), "fetch": cfg.fetch, **filter_params},
    )
    hits = [Hit(r.chunk_id, float(r.score)) for r in rows]
    hits.sort(key=lambda h: (-h.score, h.chunk_id))
    return hits


def _min_max(hits: list[Hit]) -> list[float]:
    """Scales the scores of one signal to 0..1 and returns them in the order of hits.

    The details follow the normalization-processor of OpenSearch. The lowest score becomes
    MIN_SCORE, not 0, which tells a chunk in the results from one that is not. When all scores
    are equal they become 1.
    """
    lo, hi = min(h.score for h in hits), max(h.score for h in hits)
    if hi == lo:
        return [1.0 for _ in hits]
    return [(h.score - lo) / (hi - lo) or MIN_SCORE for h in hits]


def fuse(per_signal: dict[str, list[Hit]], params: QueryDefaults) -> list[Hit]:
    """Scales the scores of each signal to 0..1 with min_max, then takes the weighted average.

    This is the method of the OpenSearch search pipeline. A chunk that is missing from the
    results of a signal scores 0 for that signal. detail carries the per-signal ranks.

    When fused scores tie, the rank in the signal that was fused first (SIGNALS order) decides,
    because the SQL of each signal already broke its ties. Breaking them again by chunk_id would
    lose that order.
    """
    # Iterates in SIGNALS order, so that the tie order does not depend on the order in which
    # the caller filled per_signal
    signals = [s for s in params.SIGNALS if s in per_signal]
    weights = {s: getattr(params, s).weight for s in signals}
    total = sum(weights.values()) or 1.0
    scores: dict[str, float] = {}
    ranks: dict[str, dict[str, int]] = {}
    for signal in signals:
        hits = per_signal[signal]
        if not hits:
            continue
        for rank, (hit, norm) in enumerate(zip(hits, _min_max(hits), strict=True), 1):
            scores[hit.chunk_id] = scores.get(hit.chunk_id, 0.0) + weights[signal] / total * norm
            ranks.setdefault(hit.chunk_id, {})[signal] = rank
    fused = [Hit(cid, score, {"ranks": ranks[cid]}) for cid, score in scores.items()]
    # The sort is stable, so ties keep the order in which they entered scores: signal order,
    # then rank within the signal. The ranks of a signal are deterministic, so every run gives
    # the same order
    fused.sort(key=lambda h: -h.score)
    return fused


async def _signal_hits(rt: Runtime, d: IndexDef, q: Query, query_text: str) -> dict[str, list[Hit]]:
    """Queries each active signal and returns signal → hits. A signal with weight 0 is skipped.

    Session parameters are set with SET LOCAL, so the queries run inside a transaction even
    though they only read.
    """
    params: QueryDefaults = q.params
    per_signal: dict[str, list[Hit]] = {}
    async with rt.db.begin() as conn:
        if params.lexical.active:
            per_signal["lexical"] = await _lexical(conn, d, q, query_text, params.lexical)
        if params.dense.active and d.dense_embedder and q.vector:
            per_signal["dense"] = await _dense(conn, d, q, params.dense)
    return per_signal


async def search(rt: Runtime, d: IndexDef, q: Query) -> list[Hit]:
    """Takes the top fetch hits of each active signal and returns the fused ranking.

    The analyzer is CPU-bound, so the query is split before the transaction opens.
    """
    params: QueryDefaults = q.params
    lex = d.index_config.lexical
    query_text = await lexical_store.query_text(lex, q.text) if params.lexical.active else ""
    try:
        per_signal = await _signal_hits(rt, d, q, query_text)
    except DBAPIError as e:
        # 42P01 undefined_table. The store of the current config does not exist yet. The
        # config was edited through SQL, or lexical_store.LAYOUT was raised, and no rebuild
        # followed
        if getattr(e.orig, "sqlstate", None) != "42P01":
            raise
        raise NotBuilt(f"index {d.id}: {e.orig.diag.message_primary}; run index rebuild") from None
    log.debug("index %s: %s", d.id, {k: len(v) for k, v in per_signal.items()})
    return fuse(per_signal, params)
