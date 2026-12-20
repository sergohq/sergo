"""Resource ids: 8 characters of base58, all made here.

The alphabet is the 58 characters left without `0 O I l` (Bitcoin's). Ids appear in API paths and
people copy them by hand, so look-alike characters are best avoided. That is for people: a model
reads characters as tokens and does not confuse them. The length is 8: one `randbelow(58**8)`
written as eight base-58 digits (46.9 bits, 1.3×10¹⁴ values). With 2 million documents a new id
collides with a probability of about 1.6×10⁻⁸, and insert_new then retries with another id. Over
MCP a model copies document ids, so a shorter id costs fewer tokens. Older rows may have
10-character ids, and mixed lengths are fine.
"""

import secrets
from collections.abc import Callable

from sqlalchemy import Table, insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
ID_LEN = 8
_SPACE = len(ALPHABET) ** ID_LEN


def new_id() -> str:
    n = secrets.randbelow(_SPACE)
    out = []
    for _ in range(ID_LEN):
        n, r = divmod(n, len(ALPHABET))
        out.append(ALPHABET[r])
    out.reverse()
    return "".join(out)


def _is_pkey_violation(e: IntegrityError) -> bool:
    """Tells an id collision from another constraint (username, token_hash).

    Retrying on the other constraints would hide the real cause.
    """
    diag = getattr(getattr(e, "orig", None), "diag", None)
    return (getattr(diag, "constraint_name", None) or "").endswith("_pkey")


async def insert_new(
    conn: AsyncConnection, table: Table, values: dict | Callable[[str], dict], tries: int = 3
) -> str:
    """Inserts one row under a new id and returns the id. On an id collision, retries with another.

    When `values` is a function it takes the id and returns the row, for tables with a column
    derived from the id, such as `original_path`. The insert runs in a SAVEPOINT because Postgres
    makes the transaction unusable after a failed statement.
    """
    for attempt in range(tries):
        rid = new_id()
        row = values(rid) if callable(values) else {**values, "id": rid}
        try:
            async with conn.begin_nested():
                await conn.execute(insert(table).values(**row))
            return rid
        except IntegrityError as e:
            if not _is_pkey_violation(e) or attempt == tries - 1:
                raise
    raise RuntimeError("unreachable")
