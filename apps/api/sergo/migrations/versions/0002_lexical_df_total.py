"""Postgres lexical scoring bm25: lexical_stats.df_total, and stored definitions moved to bm25

lexical_stats.df_total is the sum of df, from which BM25 gets the average length it normalizes
by. Rows that already exist are filled from their df table, so BM25 does not have to sum it per
query until the next count. A row whose df table is missing stays NULL; the next count fills it.

Stored Postgres definitions that predate lexical.scoring are moved to bm25 the way new ones are
made: scoring bm25, and the weight of the idf signal added to lexical, because BM25 holds the IDF
itself and the two together scored lower and ran slower than BM25 alone. lexical 0.5 + idf 0.5
becomes lexical 1.0, and lexical 0.3 + idf 0.3 + dense 0.4 becomes lexical 0.6 + dense 0.4. The
df ratio of idf (0.2 by default) moves to lexical too when lexical has none, so that bm25 leaves
common morphemes out of its first pass on a small corpus as idf did.

Revision ID: 0002_lexical_df_total
Revises: 0001_initial
Create Date: 2026-12-02
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0002_lexical_df_total'
down_revision: str | None = '0001_initial'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The same naming as sergo_search.backends.postgres.df_stats: the store's fingerprint behind
# another prefix. Copied, so this revision keeps working when the module changes
_STORE_PREFIX = 'chunk_lexical_'
_DF_PREFIX = 'lexical_df_'
# Keys of the Postgres lexical query settings that this revision introduces
_NEW_KEYS = ('scoring', 'k1', 'b')


def _to_bm25(query_defaults: dict) -> dict | None:
    lexical = dict(query_defaults.get('lexical') or {})
    if 'scoring' in lexical:
        return None
    idf = dict(query_defaults.get('idf') or {})
    lexical['weight'] = (lexical.get('weight') or 0) + (idf.get('weight') or 0)
    lexical['scoring'] = 'bm25'
    if lexical.get('max_df') is None and idf.get('max_df') is not None:
        lexical['max_df'] = idf['max_df']
    idf['weight'] = 0.0
    return {**query_defaults, 'lexical': lexical, 'idf': idf}


def _without_new_keys(query_defaults: dict) -> dict | None:
    lexical = query_defaults.get('lexical') or {}
    if not any(k in lexical for k in _NEW_KEYS):
        return None
    kept = {k: v for k, v in lexical.items() if k not in _NEW_KEYS}
    return {**query_defaults, 'lexical': kept}


def _rewrite_definitions(change) -> None:
    bind = op.get_bind()
    rows = bind.execute(
        sa.text("SELECT id, query_defaults FROM index_defs WHERE backend = 'postgres'")
    ).all()
    for id_, query_defaults in rows:
        changed = change(query_defaults)
        if changed is not None:
            bind.execute(
                sa.text('UPDATE index_defs SET query_defaults = CAST(:q AS jsonb) WHERE id = :id'),
                {'q': json.dumps(changed), 'id': id_},
            )


def upgrade() -> None:
    op.add_column('lexical_stats', sa.Column('df_total', sa.BigInteger(), nullable=True))
    bind = op.get_bind()
    for (store,) in bind.execute(sa.text('SELECT store FROM lexical_stats')).all():
        table = _DF_PREFIX + store.removeprefix(_STORE_PREFIX)
        if bind.execute(sa.text('SELECT to_regclass(:t)'), {'t': table}).scalar() is None:
            continue
        bind.execute(
            sa.text(
                f'UPDATE lexical_stats SET df_total = (SELECT coalesce(sum(df), 0) FROM {table}) '
                'WHERE store = :store'
            ),
            {'store': store},
        )
    _rewrite_definitions(_to_bm25)


def downgrade() -> None:
    # The code before this revision rejects the new keys, so they go. The weights stay where
    # upgrade moved them
    _rewrite_definitions(_without_new_keys)
    op.drop_column('lexical_stats', 'df_total')
