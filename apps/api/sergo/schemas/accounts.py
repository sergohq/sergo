"""Signing in and the signed-in person: sessions, public settings, who am I, people search, credits.
"""

from typing import Literal

from pydantic import Field

from ..public_api import CONSOLE_FIELD
from .base import Model, PersonRef, Ref, Role


class PublicUser(Model):
    id: str
    username: str = Field(description="The username — it may be an email address")
    name: str = Field(description="The display name")
    role: Role
    title: str | None = Field(None, description="A job title an admin set, if any")
    # Signed in with a password someone else set. Until POST /me/password sets a new one, only
    # /me can be called.
    password_change_required: bool = Field(False, description="Signed in with a password someone else set — "
                                                              "only the console can continue")
    # False for someone who signs in with email codes only and has no password. The Account
    # button then reads "Set a password".
    has_password: bool = Field(True, description="Whether the person has a password — false if they "
                                                 "only sign in with email codes",
                               json_schema_extra={CONSOLE_FIELD: True})
    # Whether they get important updates by email: the switch in Account (PATCH /me).
    subscribed: bool = Field(False, description="Whether the person gets important updates by "
                                                "email", json_schema_extra={CONSOLE_FIELD: True})


class Session(Model):
    token: str
    user: PublicUser


class PublicSettings(Model):
    """Install settings that can be read without signing in.

    Used by the sign-in screen (how sign-up works) and the document screen (whether the original
    loads right away).
    """

    signup: Literal["off", "approval", "open"]
    # The sign-up username must be an email address, and the account is created only after the
    # emailed link is opened.
    confirm_email: bool
    password_reset: bool  # "Forgot password?" on the sign-in screen, when mail is set up
    # How people sign in. email only when the setting is email and mail is set up, otherwise
    # password.
    sign_in: Literal["password", "email"]
    require_name: bool  # whether sign-up asks for a name; with email codes, after the first code
    # GitHub and Google sign-in buttons: only the providers with a client id and secret set.
    oauth: list[Literal["github", "google"]]
    # Linked from the consent text of the sign-up screen (SERGO_TERMS_URL, SERGO_PRIVACY_URL).
    # null when not set.
    terms_url: str | None
    privacy_url: str | None
    # The user documentation (SERGO_DOCS_URL, with the trailing /), for the console's Docs and
    # help links. null when not set.
    docs_url: str | None
    original_on_demand: bool
    max_file_mb: int  # the console checks against it before uploading; the server decides
    # The first admin is still to be created. open: the console shows the setup screen
    # (POST /auth/setup). expired: its time ran out, and restarting the api opens it again. null:
    # there is an admin.
    setup: Literal["open", "expired"] | None


class StorageUse(Model):
    """The total size of the originals a person uploaded.

    Files in Trash count until they are deleted for good.
    """

    used_bytes: int = Field(description="The size of the originals this person uploaded, files in Trash included")
    # null when there is no limit (an admin, or a total limit of 0).
    limit_bytes: int | None = Field(description="How much their uploads may add up to, or null for no limit")
    max_file_bytes: int = Field(description="The largest file one upload may be")


class SignupResult(Model):
    # unconfirmed: a confirmation mail was sent, and the account is created when its link is
    # opened (pending and active come after that).
    status: Literal["unconfirmed", "pending", "active"]
    token: str | None = None
    user: PublicUser | None = None


class EmailCodeResult(Model):
    # name_required: the code is right and the account is new, but there is no name. The client
    # sends the same code again with a name (the code is still valid).
    status: Literal["active", "pending", "name_required"]
    token: str | None = None
    user: PublicUser | None = None


class KeyIdentity(Model):
    type: Literal["agent", "personal"] = Field(description="An agent key or a personal key")
    access: Literal["read", "read_write"] = Field(description="`read_write` can also upload")
    masked: str = Field(description="The key with most of it hidden, as the console shows it")
    agent_key: Ref | None = Field(None, description="For an agent key, its id and name")


class Me(Model):
    user: PublicUser | None = Field(None, description="The person, when called from a console session")
    key: KeyIdentity | None = Field(None, description="The key, when called with a key")


class Person(Model):
    """One row of people search: what to pick from when adding a manager."""

    username: str
    name: str
    title: str | None = None


class PersonRefList(Model):
    items: list[PersonRef]


class PersonList(Model):
    items: list[Person]
    # Whether only whole-username matches were looked for. Answered for an empty q too, so the
    # console can pick its hint before anything is typed.
    exact: bool


class CreditEntry(Model):
    id: int
    kind: Literal["grant", "revoke", "adjust", "reserve", "settle"]
    # What this entry changed in the balance (display unit). The account's `balance` is the
    # balance itself.
    delta_balance: float
    delta_reserved: float  # what this entry changed in the reservation
    document: Ref | None  # name is None when the document was deleted
    job_id: int | None
    actor: str | None
    note: str | None
    created_at: str


class CreditAccount(Model):
    unit: Literal["$", "₩", "€", "cr"]
    balance: float
    reserved: float
    available: float  # balance - reserved: what approval checks
    entries: list[CreditEntry]
