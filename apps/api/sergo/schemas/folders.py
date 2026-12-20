"""Folders and what is done to a selection: managers, the keys that read a folder or document, batch
results, the trash.
"""

from typing import Literal

from pydantic import BaseModel, Field

from .base import Model, PersonRef, Ref


class Manager(Model):
    """A person who manages a folder or a document.

    `inherited_from` is the folder above when the access is inherited. `owner` is set for the
    owner of the personal root the item is in.
    """

    username: str | None = Field(description="The person's username — it may be an email address. Null when you "
                                             "call with a key: keys see people's names only")
    name: str
    inherited_from: Ref | None = Field(None, description="The folder above that this person manages, when "
                                                         "their access comes from there")
    # Listed first, and cannot be removed.
    owner: bool = Field(False, description="Whether this is the owner — the person whose My documents it is in")


class ManagerList(Model):
    items: list[Manager]


class ManagerBody(BaseModel):
    username: str


class FolderRef(Model):
    """A reference to a folder. The path is for display: a personal root reads "<name>'s documents"."""

    id: str
    name: str
    path: str


class Folder(Model):
    id: str
    name: str
    parent_id: str | None
    personal: bool
    own_root: bool = False
    synced: bool
    managers: list[Manager]
    created_at: str | None = None
    created_by: PersonRef | None = None


class FolderList(Model):
    items: list[Folder]


class AgentKeyReader(Model):
    """An agent key that reads this folder or document.

    It reads it through a folder (this one or one above) or as a single file.
    """

    id: str
    name: str
    managers: list[PersonRef]
    mine: bool  # a key the viewer manages; the console links to the key only then
    via: Literal["folder", "document"]


class AgentKeyReaderList(Model):
    items: list[AgentKeyReader]


class BatchResult(Model):
    count: int  # how many actually changed; those already in that state do not count


class MoveResult(Model):
    """The result of a move. A dry run has the same shape, with count as how many would move."""

    count: int
    dry_run: bool
    loses_access: list[PersonRef]
    gains_access: list[PersonRef]
    # Moving something out of another person's space hands over ownership: the former owners and
    # the new one. Empty when ownership does not change.
    owners_from: list[PersonRef] = []
    owner_to: PersonRef | None = None


class TrashItem(Model):
    id: str
    name: str
    # folder: a folder trashed as a whole. Restoring it brings back what was trashed inside it.
    kind: Literal["document", "folder"] = "document"
    folder_path: str  # where it was
    deleted_by: PersonRef
    deleted_at: str
    purge_at: str


class TrashList(Model):
    items: list[TrashItem]
