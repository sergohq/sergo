"""The current principal: a person (sign-in token) or a key (sgk_).

Both arrive in the same header and are told apart by the prefix.
"""

from dataclasses import dataclass

from fastapi import Request
from sqlalchemy import RowMapping, Table, func, or_, select, update

from ..core import ratelimit
from ..core.db import agent_keys, async_engine, personal_keys, users
from ..core.errors import ApiError
from . import keys


@dataclass
class Principal:
    kind: str  # "user" | "key"
    # The person: the owner of the token, or the person a personal key (sgk_u_, sgk_uw_) belongs to
    user: RowMapping | None = None
    # Set only for a key: type (agent or personal), id, masked, access, agent_key_id,
    # agent_key_name, user_id, folder_ids. When the call came with the value from before a roll,
    # masked is that of the old value
    key: dict | None = None
    end_user: str | None = None  # X-Sergo-End-User, for the audit log only
    via: str = "api"  # "api" | "mcp": lets the audit log tell which door a key came through
    # The person trying a search in the console with an agent key's scope. The audit log names
    # this person
    tried_by: RowMapping | None = None

    @property
    def display(self) -> str:
        """The name written to the audit log. A key appears in its masked form."""
        if self.kind == "key":
            return self.key["masked"]
        return self.user["name"]

    @property
    def can_write(self) -> bool:
        # Among keys only sgk_uw_ can write. A person's token has that person's permissions
        return self.kind == "user" or self.key["access"] == "read_write"


def bearer(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if not header.startswith("Bearer "):
        raise ApiError(401, "no_auth", "No credentials — send a login token or an sgk_ key in the Authorization header")
    return header.removeprefix("Bearer ")


async def key_principal(request: Request, token: str) -> Principal:
    """Verifies an sgk_ key and returns its principal. REST and MCP both come through here."""
    # 1. Format and checksum: a malformed key is rejected without touching the database.
    if not keys.validate(token):
        raise ApiError(401, "bad_key", "Malformed key — the prefix or checksum doesn't match, so check the value wasn't truncated when copied")
    prefix = keys.validate(token)
    table = agent_keys if prefix == "sgk_s_" else personal_keys
    async with async_engine().begin() as conn:
        row, current = await _find_value(conn, table, keys.sha256(token))
        if row is None:
            raise ApiError(401, "unknown_key", "This key was revoked, or never issued")
        # REST and MCP both come through here. A rolled key with two live values counts as one
        # key. The per key-and-IP limit is the main one; the per-key total caps a key that many
        # callers share (off by default). Spend only when both have room.
        key, here = f"{prefix}{row['id']}", f"{prefix}{row['id']}|{ratelimit.client_ip(request)}"
        ratelimit.KEY_IP.check(here)
        ratelimit.KEY.check(key)
        ratelimit.KEY_IP.spend(here)
        ratelimit.KEY.spend(key)
        masked = row["masked"] if current else row["previous_masked"]
        if table is agent_keys:
            key = {"type": "agent", "id": row["id"], "masked": masked, "access": "read",
                   "agent_key_id": row["id"], "agent_key_name": row["name"], "user_id": None, "folder_ids": []}
            return Principal(kind="key", key=key, end_user=request.headers.get("x-sergo-end-user"))
        # A personal key is bound to its user and stops working once the user is not active.
        user = (await conn.execute(select(users).where(users.c.id == row["user_id"]))).mappings().first()
        if not user or user["status"] != "active":
            raise ApiError(401, "unknown_key", "This key was revoked, or never issued")
    key = {"type": "personal", "id": row["id"], "masked": masked, "access": row["access"],
           "agent_key_id": None, "agent_key_name": None, "user_id": row["user_id"],
           "folder_ids": list(row["folder_ids"] or [])}
    return Principal(kind="key", user=user, key=key, end_user=request.headers.get("x-sergo-end-user"))


async def _find_value(conn, table: Table, digest: str) -> tuple[RowMapping | None, bool]:
    """2. Finds the key by hash: the current value, or a rolled key's old value before its cutoff.

    The cutoff is compared here, so the old value stops working at that exact moment
    (housekeeping only clears expired values afterwards). Updates last_used_at of the value
    that matched. Returns (row, whether the current value matched).
    """
    row = (await conn.execute(select(table).where(or_(
        table.c.secret_hash == digest,
        (table.c.previous_secret_hash == digest) & (table.c.previous_expires_at > func.now()),
    )))).mappings().first()
    if row is None:
        return None, False
    current = row["secret_hash"] == digest
    used = {"last_used_at": func.now()} if current else {"previous_last_used_at": func.now()}
    await conn.execute(update(table).where(table.c.id == row["id"]).values(**used))
    return row, current
