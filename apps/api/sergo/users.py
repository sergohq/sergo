"""Commands for handling accounts from the server: fixing an account when nobody can do it in
the console, and listing who gets updates by email.

When the only admin forgets the password, the console offers no way back: the admin's username
is not an email address, so no reset link can be sent, and there is no other admin to reset it.
This path is only for people with a shell on the server, so it has no API.

set-password admin also creates the first admin when there is none, instead of the console's
setup screen: for a server that is already reachable from outside, or one set up by scripts.

    docker compose exec api python -m sergo.users set-password admin
    docker compose exec api python -m sergo.users subscribers > subscribers.tsv
"""

import asyncio
import secrets

import typer
from sqlalchemy import insert, select

from .access import auth, bootstrap
from .core.db import async_engine, audit_log, dispose, users

cli = typer.Typer(add_completion=False, no_args_is_help=True)


@cli.callback()
def main() -> None:
    """Fix an account from the server, or list who gets updates by email."""
    # A callback keeps every command named. Without one Typer drops the name of a single command


async def _set_password(username: str, password: str, change_required: bool) -> str | None:
    """Sets the password and ends the sessions and reset links.

    Returns the account's status, "created" for a first admin made here, or None when there is
    no such account.
    """
    password_hash = await asyncio.to_thread(auth.hash_password, password)
    try:
        async with async_engine().begin() as conn:
            row = (await conn.execute(select(users.c.id, users.c.status)
                                      .where(users.c.username == username))).first()
            if row is None:
                if username != bootstrap.ADMIN["username"]:
                    return None
                if not await bootstrap.create_admin(conn, password_hash, change_required):
                    return None
                await conn.execute(insert(audit_log).values(
                    actor="system", action="admin created on the server", target=username))
                return "created"
            await conn.execute(users.update().where(users.c.id == row.id).values(
                password_hash=password_hash, password_change_required=change_required))
            await auth.end_sessions(conn, row.id)
            # Done outside the console, so the actor is not a person: "system", as for purges
            await conn.execute(insert(audit_log).values(
                actor="system", action="password set on the server", target=username))
        return row.status
    finally:
        await dispose()


@cli.command("set-password")
def set_password(
    username: str = typer.Argument(..., help="The account to fix, like admin"),
    made_up: bool = typer.Option(False, "--random", help="Make up a password and print it. "
                                 "They choose their own at the next sign-in"),
) -> None:
    """Set someone's password. Ends their sessions and any reset link they were sent.
    With no admin yet, `set-password admin` creates the first admin."""
    username = username.strip().lower()
    if made_up:
        password = secrets.token_urlsafe(12)
    else:
        password = typer.prompt("New password", hide_input=True, confirmation_prompt=True)
        if len(password) < 8:
            typer.echo("use at least 8 characters", err=True)
            raise typer.Exit(1)
    # A made-up password stays visible in the terminal, so it must be changed at the next
    # sign-in
    status = asyncio.run(_set_password(username, password, change_required=made_up))
    if status is None:
        typer.echo(f"no account named {username}", err=True)
        raise typer.Exit(1)
    if status == "created":
        typer.echo(f"created the first admin — sign in as {username}")
    else:
        typer.echo(f"set a new password for {username} — their sessions have ended")
    if made_up:
        typer.echo(f"password: {password} (they choose their own at the next sign-in)")
    if status not in ("active", "created"):
        typer.echo(f"note: this account is {status}, so it can't sign in until that changes")


async def _subscribers() -> list[tuple[str, str, str]]:
    try:
        async with async_engine().connect() as conn:
            rows = (await conn.execute(
                select(users.c.username, users.c.name, users.c.subscribed_at)
                .where(users.c.subscribed_at.is_not(None), users.c.status == "active")
                .order_by(users.c.subscribed_at))).all()
        return [(r.username, r.name, r.subscribed_at.isoformat()) for r in rows]
    finally:
        await dispose()


@cli.command("subscribers")
def subscribers() -> None:
    """Print who agreed to get updates by email, as tab-separated lines: email, name, agreed at.
    Active accounts only — load it into whatever sends your newsletter."""
    # Sending is left to a tool outside Sergo: this only prints the list. Someone whose username
    # is not an email address (the bootstrap admin, for example) has no address to send to
    for username, name, agreed in asyncio.run(_subscribers()):
        if "@" in username:
            typer.echo(f"{username}\t{name}\t{agreed}")


if __name__ == "__main__":
    cli()
