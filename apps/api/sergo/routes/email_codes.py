"""Email codes: a six-digit code sent by mail signs a person in, or signs them up."""

import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as upsert
from sqlalchemy.ext.asyncio import AsyncConnection

from .. import schemas
from ..access import auth
from ..access.accounts import EMAIL_RE, USERNAME_LEN, create_account, public_user
from ..core import mail, ratelimit, settings
from ..core.db import async_engine, email_codes, users
from ..core.errors import ApiError, no_route

router = APIRouter(prefix="/v1")


CODE_TRIES = 5  # wrong tries before a code is cut off: 6 digits could otherwise be guessed


def _code_hash(email: str, code: str) -> str:
    # The address is mixed in, so the same code hashes differently for each row.
    return auth.token_hash(f"{email}:{code}")


class EmailCodeRequest(BaseModel):
    email: str


@router.post("/auth/email-code", status_code=204)
async def request_email_code(body: EmailCodeRequest, request: Request,
                             background: BackgroundTasks) -> None:
    """Sends an email code: a 6-digit code and a link in one email.

    An existing account signs in with it; an unknown address signs up with it (when sign-up is
    open). The answer is the same 204 either way. A new request cuts the earlier code and link.
    Only on an installation that signs in by email code."""
    async with async_engine().connect() as conn:
        values = await settings.current(conn)
    if not settings.signs_in_by_email(values):
        raise no_route()
    ratelimit.MAIL_IP.take(ratelimit.client_ip(request))
    email = body.email.strip().lower()
    if len(email) > USERNAME_LEN[1] or not EMAIL_RE.match(email):
        raise ApiError(422, "invalid_email", "Enter an email address")
    ratelimit.MAIL.take(email)
    async with async_engine().begin() as conn:
        known = await conn.scalar(select(users.c.id).where(users.c.username == email))
        # Nothing is sent to an unknown address while sign-up is off: even the right code
        # would have no account to create (same shape as forgot-password).
        if known is None and values["signup"] == "off":
            return
        code = f"{secrets.randbelow(10 ** 6):06d}"
        token, digest = auth.new_token()
        expires = datetime.now(timezone.utc) + timedelta(minutes=mail.CODE_MINUTES)
        fresh = {"code_hash": _code_hash(email, code), "token_hash": digest, "attempts": 0,
                 "expires_at": expires}
        stmt = upsert(email_codes).values(email=email, **fresh)
        await conn.execute(stmt.on_conflict_do_update(index_elements=[email_codes.c.email],
                                                      set_={**fresh, "created_at": func.now()}))
    background.add_task(mail.send_email_code, email, code, token)


class EmailCodeVerify(BaseModel):
    """Either the emailed code (email + code) or the link (token).

    `name` is only for a new account that needs one (after a name_required answer).
    `subscribed` is the updates-by-email choice for an account this call creates. It is taken
    here and not with the code request, because a request can come from someone who does not
    own the address. It is ignored for an existing account (changed in Account)."""
    email: str | None = None
    code: str | None = None
    token: str | None = None
    name: str | None = Field(None, max_length=80)
    subscribed: bool = False


@router.post("/auth/email-code/verify", response_model=schemas.EmailCodeResult,
             response_model_exclude_none=True)
async def verify_email_code(body: EmailCodeVerify, request: Request) -> dict:
    """Verifies an emailed code or link.

    An existing account gets a session (or pending while it waits for approval); an unknown
    address gets an account the same way as sign-up. A used code and link are deleted. When a
    new account needs a name (require_name), answers name_required and keeps the code."""
    async with async_engine().connect() as conn:
        values = await settings.current(conn)
    if not settings.signs_in_by_email(values):
        raise no_route()
    email = (body.email or "").strip().lower()
    tries = f"{ratelimit.client_ip(request)}|{email}"
    # Only wrong codes count: as in login, take first and refund on a match (or on a refusal
    # that comes after a match).
    counted = not body.token
    if counted:
        ratelimit.LOGIN.take(tries)
    try:
        async with async_engine().begin() as conn:
            found = await _use_code(conn, values, body, email)
    except ApiError:
        if counted:
            ratelimit.LOGIN.refund(tries)
        raise
    if found is None:
        if body.token:
            raise ApiError(422, "bad_link",
                           "This link has expired or was already used — ask for a new code")
        raise ApiError(422, "bad_code", "That code is wrong or has expired — ask for a new one")
    if counted:
        ratelimit.LOGIN.refund(tries)
    return found


async def _use_code(conn: AsyncConnection, values: dict, body: EmailCodeVerify,
                    email: str) -> dict | None:
    """Returns the result on a match and None on a miss.

    A miss has to record the attempt in this transaction, so it does not raise.
    """
    live = email_codes.c.expires_at > func.now()
    # Lock the row: the same code arriving twice at once is used only once.
    if body.token:
        mine = email_codes.c.token_hash == auth.token_hash(body.token)
    else:
        mine = email_codes.c.email == email
    found = select(email_codes).where(mine, live).with_for_update()
    row = (await conn.execute(found)).mappings().first()
    if row is None:
        return None
    if not body.token:
        code = re.sub(r"\s", "", body.code or "")  # pasted with the email's spacing still works
        if not hmac.compare_digest(row["code_hash"], _code_hash(email, code)):
            if row["attempts"] + 1 >= CODE_TRIES:
                await conn.execute(delete(email_codes).where(email_codes.c.email == row["email"]))
            else:
                await conn.execute(email_codes.update().where(email_codes.c.email == row["email"])
                                   .values(attempts=email_codes.c.attempts + 1))
            return None
    email = row["email"]
    user = (await conn.execute(select(users).where(users.c.username == email))).mappings().first()
    name = (body.name or "").strip() or None
    if user is None:
        # Sign-up was switched off after the code was sent.
        if values["signup"] == "off":
            raise no_route()
        if values["require_name"] and not name:
            return {"status": "name_required"}
    await conn.execute(delete(email_codes).where(email_codes.c.email == email))
    if user is None:
        return await create_account(conn, email, name, None, values["signup"], body.subscribed)
    # Pending and inactive follow the rules of password login, and are revealed only after the
    # caller proved they own the address.
    if user["status"] == "pending":
        return {"status": "pending"}
    if user["status"] != "active":
        raise ApiError(401, "inactive", "This account has been deactivated")
    token = await auth.issue_session(conn, user["id"])
    return {"status": "active", "token": token, "user": public_user(user)}
