"""Agent keys and personal keys, as their owners see them."""

from typing import Literal

from pydantic import BaseModel

from .base import Model, PersonRef


class ScopeItem(Model):
    """One thing an agent key reads: a folder (with its subfolders) or a file.

    When it was deleted, `deleted` is set and the name and path are empty.
    """

    type: Literal["folder", "document"]
    id: str
    name: str
    # For a folder its own path, for a file the path of the folder it is in.
    path: str
    deleted: bool = False


class PreviousValue(Model):
    """The value from before a roll, which keeps working until expires_at.

    last_used_at tells whether it is still in use.
    """

    masked: str
    expires_at: str
    last_used_at: str | None


class AgentKey(Model):
    id: str
    name: str
    description: str | None = None
    scope: list[ScopeItem]
    managers: list[PersonRef]
    # The current value. None after an admin revoked it (a manager rolls a new one).
    masked: str | None
    issued_by: PersonRef | None
    issued_at: str | None
    # The person the value was issued to no longer manages this key. The key keeps working;
    # this only flags it.
    issuer_lost_manager: bool = False
    last_used_at: str | None
    previous: PreviousValue | None = None
    created_at: str


class AgentKeyWithValue(AgentKey):
    value: str  # in this response only, never shown again


class AgentKeyList(Model):
    items: list[AgentKey]


class PersonalKey(Model):
    id: str
    access: Literal["read", "read_write"]
    # Empty: everything the owner sees. Otherwise the intersection with these folders and their
    # subfolders.
    folder_ids: list[str]
    masked: str
    created_at: str
    last_used_at: str | None
    previous: PreviousValue | None = None


class PersonalKeyWithValue(PersonalKey):
    value: str


class PersonalKeyList(Model):
    items: list[PersonalKey]


# The body of a roll, for agent keys and personal keys alike: when the old value stops working.
class Roll(BaseModel):
    expire_old: Literal["now", "1h", "24h", "7d"]
