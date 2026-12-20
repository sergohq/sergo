"""Sign-up with a username and a password, and the link that confirms the email address."""

import asyncio
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as upsert

from .. import schemas
from ..access import auth
from ..access.accounts import (
    EMAIL_RE,
    USERNAME_LEN,
    USERNAME_RE,
    check_free,
    create_account,
    strong_password,
)
from ..core import mail, ratelimit, settings
from ..core.db import async_engine, signup_confirmations
from ..core.errors import ApiError

router = APIRouter(prefix="/v1")


class SignupBody(BaseModel):
    """Sign-up form.

    `name` is optional unless require_name is on; left empty, it defaults to the username.
    Screens and paths show the display name, so without one a new person would show up as their
    email address until an admin set a name. People with the same name are told apart by id in
    paths, and lists show the username alongside.
    """
    username: str
    # An installation that confirms email takes neither the password nor `subscribed` here but
    # on the screen the link opens (confirm_signup): whoever sent the form may not own the
    # address.
    password: str | None = None
    name: str | None = Field(None, max_length=80)
    subscribed: bool = False  # updates by email: a checkbox on the sign-up screen, off by default


@router.post("/auth/signup", status_code=201, response_model=schemas.SignupResult,
             response_model_exclude_none=True)
async def signup(body: SignupBody, request: Request, background: BackgroundTasks) -> dict:
    """Signs a person up, in the sign-up mode set in Admin › Settings (default: SERGO_SIGNUP).

    With approval, the user is created with status=pending and nothing else happens. The
    personal root folder is created at approval time, so a pending user owns nothing, which is
    why a rejection is just a row delete.

    An installation that confirms email creates no users row yet and only sends the
    confirmation email. Opening the link and setting a password (confirm_signup) creates the
    account the same way as above. The form's password and `subscribed` are not used then.

    The route does not exist on an installation that signs in by email code: accounts are
    created by code only (verify_email_code). Password sign-up left open there would be a way
    to create an account without confirming the address.
    """
    async with async_engine().connect() as conn:
        values = await settings.current(conn)
    mode = values["signup"]
    if mode == "off":
        # A switched-off surface looks the same as one that does not exist.
        raise ApiError(404, "not_found", "No such route, or it isn't implemented yet")
    if settings.signs_in_by_email(values):
        raise ApiError(404, "not_found", "No such route, or it isn't implemented yet")
    # Rejected attempts count too: knocking with invalid usernames uses the same door.
    ratelimit.SIGNUP.take(ratelimit.client_ip(request))

    username = body.username.strip().lower()
    lo, hi = USERNAME_LEN
    if not (lo <= len(username) <= hi) or not USERNAME_RE.match(username):
        raise ApiError(422, "invalid_username", "Username must be lowercase letters, digits, and . + - _ — or an email address")
    confirm = settings.confirms_email(values)
    if confirm and not EMAIL_RE.match(username):
        raise ApiError(422, "email_required",
                       "Sign up with your email address — we send a link there to confirm it")
    name = (body.name or "").strip() or None
    if values["require_name"] and not name:
        raise ApiError(422, "name_required", "Enter your name")
    if confirm:
        # Repeated sign-ups with one address must not fill someone else's mailbox.
        ratelimit.MAIL.take(username)
        async with async_engine().begin() as conn:
            await check_free(conn, username)
            token, digest = auth.new_token()
            expires = datetime.now(timezone.utc) + timedelta(hours=mail.CONFIRM_HOURS)
            # One per address: signing up again cuts the earlier link and issues a new one,
            # because whoever came first may not own the address.
            stmt = upsert(signup_confirmations).values(
                token_hash=digest, username=username, name=name, expires_at=expires)
            await conn.execute(stmt.on_conflict_do_update(
                index_elements=[signup_confirmations.c.username],
                set_={"token_hash": digest, "name": name, "created_at": func.now(), "expires_at": expires}))
        background.add_task(mail.send_signup_confirmation, username, token)
        return {"status": "unconfirmed"}

    password = strong_password(body.password)
    # Hashing is argon2 too: before the transaction opens, in a thread (same reason as login).
    password_hash = await asyncio.to_thread(auth.hash_password, password)
    async with async_engine().begin() as conn:
        await check_free(conn, username)
        return await create_account(conn, username, name, password_hash, mode, body.subscribed)


class SignupConfirm(BaseModel):
    """What the person who opened the confirmation link sets: the password and updates by email.

    The sign-up form does not take them, because whoever sent it may not own the address.
    """
    token: str
    password: str
    subscribed: bool = False


def _bad_signup_link() -> ApiError:
    return ApiError(422, "bad_link",
                    "This link has expired or was already used — sign up again to get a new one")


@router.post("/auth/signup/confirm", response_model=schemas.SignupResult,
             response_model_exclude_none=True)
async def confirm_signup(body: SignupConfirm) -> dict:
    """Completes sign-up from the link in the confirmation email.

    Sets the password and creates the account, then continues as sign-up does (a session with
    open, waiting for approval with approval). The link works once. If sign-up was switched
    off in the meantime, the route does not exist."""
    password = strong_password(body.password)
    live = (signup_confirmations.c.token_hash == auth.token_hash(body.token),
            signup_confirmations.c.expires_at > func.now())
    async with async_engine().connect() as conn:
        if (await settings.current(conn))["signup"] == "off":
            raise ApiError(404, "not_found", "No such route, or it isn't implemented yet")
        # Checked before hashing: a link that does not match must not cost an argon2 run.
        if (await conn.execute(select(signup_confirmations.c.username).where(*live))).first() is None:
            raise _bad_signup_link()
    password_hash = await asyncio.to_thread(auth.hash_password, password)
    async with async_engine().begin() as conn:
        mode = (await settings.current(conn))["signup"]
        if mode == "off":
            raise ApiError(404, "not_found", "No such route, or it isn't implemented yet")
        # Delete and fetch in one statement: if the same link arrives twice at once, one wins.
        row = (await conn.execute(delete(signup_confirmations).where(*live)
                                  .returning(signup_confirmations))).mappings().first()
        if row is None:
            raise _bad_signup_link()
        # The same username may have been created another way (by an admin, or by sign-up
        # without confirmation) while the link was pending. The rollback keeps the row.
        await check_free(conn, row["username"])
        return await create_account(conn, row["username"], row["name"], password_hash, mode, body.subscribed)
