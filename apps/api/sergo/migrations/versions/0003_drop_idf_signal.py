"""The idf signal is gone: drop its settings from stored Postgres definitions

The code no longer has the signal and rejects unknown keys, so a stored "idf" would leave the
definition unreadable. 0002 already set its weight to 0 and moved it to lexical; a weight still
left on it is moved the same way before the key goes. The df statistics stay: BM25 reads them.

Downgrade puts nothing back: the code before this revision fills a missing idf with its default,
which is off.

Revision ID: 0003_drop_idf_signal
Revises: 0002_lexical_df_total
Create Date: 2026-12-02
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0003_drop_idf_signal'
down_revision: str | None = '0002_lexical_df_total'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _without_idf(query_defaults: dict) -> dict | None:
    if 'idf' not in query_defaults:
        return None
    rest = {k: v for k, v in query_defaults.items() if k != 'idf'}
    moved = (query_defaults['idf'] or {}).get('weight') or 0
    if moved:
        lexical = dict(rest.get('lexical') or {})
        lexical['weight'] = (lexical.get('weight') or 0) + moved
        rest['lexical'] = lexical
    return rest


def upgrade() -> None:
    bind = op.get_bind()
    rows = bind.execute(
        sa.text("SELECT id, query_defaults FROM index_defs WHERE backend = 'postgres'")
    ).all()
    for id_, query_defaults in rows:
        changed = _without_idf(query_defaults)
        if changed is not None:
            bind.execute(
                sa.text('UPDATE index_defs SET query_defaults = CAST(:q AS jsonb) WHERE id = :id'),
                {'q': json.dumps(changed), 'id': id_},
            )


def downgrade() -> None:
    pass
