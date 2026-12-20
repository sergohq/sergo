"""Signing in and out, the public settings, the first admin's setup screen, and getting back
in after a forgotten password.
"""

import asyncio
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Request
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as upsert

from .. import schemas
from ..access import auth, bootstrap, enforcement
from ..access.accounts import EMAIL_RE, public_user, strong_password
from ..access.principal import bearer
from ..core import config, mail, ratelimit, settings
from ..core.db import async_engine, password_resets, users
from ..core.errors import ApiError, no_route

router = APIRouter(prefix="/v1")


class LoginBody(BaseModel):
    username: str
    password: str


@router.post("/auth/login", response_model=schemas.Session)
async def login(body: LoginBody, request: Request) -> dict:
    # Sign-up normalizes to lowercase, so login looks the name up the same way: a person who
    # types their email in capitals still gets in.
    username = body.username.strip().lower()
    # Only failures count. Once they are used up, even the right password has to wait, so the
    # answer does not reveal whether it was right. The attempt is taken before waiting on the
    # DB and argon2 and refunded on success: only checking what is left would let a burst of
    # parallel requests all through.
    tries = f"{ratelimit.client_ip(request)}|{username}"
    ratelimit.LOGIN.take(tries)
    async with async_engine().connect() as conn:
        row = (await conn.execute(select(users).where(users.c.username == username))).mappings().first()

    # argon2 burns tens of ms of CPU; on the event loop it would stall the server meanwhile.
    # Release the connection first, then hash in a thread.
    ok = row is not None and await asyncio.to_thread(
        auth.verify_password, row["password_hash"], body.password)
    if not ok:
        raise ApiError(401, "bad_login", "Wrong username or password")
    ratelimit.LOGIN.refund(tries)
    if row["status"] != "active":
        # Pending and inactive call for different things from the user: a pending account only
        # has to wait. The console picks its wording from this code.
        if row["status"] == "pending":
            raise ApiError(401, "pending_approval",
                           "This account is waiting for an admin to approve it")
        raise ApiError(401, "inactive", "This account has been deactivated")

    async with async_engine().begin() as conn:
        token = await auth.issue_session(conn, row["id"])
    return {"token": token, "user": public_user(row)}


@router.get("/settings", response_model=schemas.PublicSettings)
async def public_settings() -> dict:
    """Installation settings that can be read without signing in.

    They cover the sign-in method, the sign-up and forgot-password links on the sign-in screen,
    the name field and terms links on the sign-up screen, the address of the user docs, whether
    opening a document fetches the original right away, the size limit of one file, and whether
    the first admin is still to be created (the setup screen)."""
    async with async_engine().connect() as conn:
        values = await settings.current(conn)
        setup = await bootstrap.setup_state(conn)
    return {"signup": values["signup"], "confirm_email": settings.confirms_email(values),
            "password_reset": mail.enabled(),
            "sign_in": "email" if settings.signs_in_by_email(values) else "password",
            "require_name": values["require_name"],
            "oauth": list(config.OAUTH_PROVIDERS),
            "original_on_demand": values["original_on_demand"],
            "max_file_mb": values["max_file_mb"],
            "terms_url": config.TERMS_URL or None, "privacy_url": config.PRIVACY_URL or None,
            "docs_url": config.DOCS_URL or None,
            "setup": setup}


class SetupBody(BaseModel):
    password: str


@router.post("/auth/setup", response_model=schemas.Session)
async def setup(body: SetupBody, request: Request) -> dict:
    """Creates the first admin (username admin) with the password given, and signs it in.

    Only while the setup screen is open: the api started with no admin, at most SETUP_MINUTES
    ago (bootstrap). GET /settings says whether it is. The password is the admin's own, so no
    change is asked at the first sign-in."""
    async with async_engine().connect() as conn:
        state = await bootstrap.setup_state(conn)
    if state is None:
        raise no_route()
    if state == "expired":
        raise ApiError(403, "setup_expired",
                       "The time to create the admin has passed — restart the api, or run "
                       "`python -m sergo.users set-password admin` on the server")
    ratelimit.SIGNUP.take(ratelimit.client_ip(request))
    password_hash = await asyncio.to_thread(auth.hash_password, strong_password(body.password))
    async with async_engine().begin() as conn:
        # Lost to another setup sent at the same moment
        if not await bootstrap.create_admin(conn, password_hash, change_required=False):
            raise no_route()
        await enforcement.audit(conn, bootstrap.ADMIN, "admin created at setup", "admin")
        admin_id = bootstrap.ADMIN["id"]
        row = (await conn.execute(select(users).where(users.c.id == admin_id))).mappings().first()
        token = await auth.issue_session(conn, admin_id)
    bootstrap.setup_done()
    return {"token": token, "user": public_user(row)}


@router.post("/auth/logout", status_code=204)
async def logout(request: Request) -> None:
    """Ends this session.

    Answers 204 for an already ended token or a key as well: logout only has to look like it
    always succeeds."""
    token = bearer(request)
    if token.startswith("sgk_"):
        return  # a key has no logout: it is revoked in Agent keys
    async with async_engine().begin() as conn:
        await auth.end_session(conn, token)


class ResetRequest(BaseModel):
    username: str


@router.post("/auth/password-reset", status_code=204)
async def request_password_reset(body: ResetRequest, request: Request,
                                 background: BackgroundTasks) -> None:
    """Forgot password: sends a reset link to an active account whose username is an email address.

    The answer is the same 204 whether or not the account exists, so it does not reveal that.
    The rate limit counts either way too. The route does not exist on an installation without
    mail."""
    if not mail.enabled():
        raise ApiError(404, "not_found", "No such route, or it isn't implemented yet")
    username = body.username.strip().lower()
    ratelimit.MAIL_IP.take(ratelimit.client_ip(request))
    ratelimit.MAIL.take(username)
    async with async_engine().begin() as conn:
        user_id = await conn.scalar(select(users.c.id).where(users.c.username == username,
                                                             users.c.status == "active"))
        if user_id is None or not EMAIL_RE.match(username):
            return
        token, digest = auth.new_token()
        expires = datetime.now(timezone.utc) + timedelta(minutes=mail.RESET_MINUTES)
        # One per person: a new request cuts the earlier link.
        stmt = upsert(password_resets).values(token_hash=digest, user_id=user_id,
                                              expires_at=expires)
        await conn.execute(stmt.on_conflict_do_update(
            index_elements=[password_resets.c.user_id],
            set_={"token_hash": digest, "created_at": func.now(), "expires_at": expires}))
    background.add_task(mail.send_password_reset, username, token)


class ResetPassword(BaseModel):
    token: str
    new_password: str


def _bad_reset() -> ApiError:
    return ApiError(422, "bad_link", "This link has expired or was already used — ask for a new one")


@router.post("/auth/password-reset/confirm", status_code=204)
async def reset_password(body: ResetPassword) -> None:
    """Sets a new password from a reset link.

    The link works once, and all of the person's sessions end. This also clears
    password_change_required for a person who had to sign in with a password someone else
    set."""
    if len(body.new_password) < 8:
        raise ApiError(422, "weak_password", "Password must be at least 8 characters")
    digest = auth.token_hash(body.token)
    live = (password_resets.c.token_hash == digest) & (password_resets.c.expires_at > func.now())
    # The link is checked first: an arbitrary token must not cost an argon2 run.
    async with async_engine().connect() as conn:
        if await conn.scalar(select(password_resets.c.user_id).where(live)) is None:
            raise _bad_reset()
    password_hash = await asyncio.to_thread(auth.hash_password, body.new_password)
    async with async_engine().begin() as conn:
        used = delete(password_resets).where(live).returning(password_resets.c.user_id)
        user_id = await conn.scalar(used)
        user = user_id and (await conn.execute(select(users).where(
            users.c.id == user_id, users.c.status == "active"))).mappings().first()
        if not user:
            raise _bad_reset()
        await conn.execute(users.update().where(users.c.id == user_id)
                           .values(password_hash=password_hash, password_change_required=False))
        await auth.end_sessions(conn, user_id)
        await enforcement.audit(conn, user, "password reset by email", user["username"])
