"""Notices: what everyone sees, and what an admin edits."""

from typing import Literal

from .base import Model, PersonRef

NoticeKind = Literal["info", "warning"]
NoticePlacement = Literal["popup", "banner", "both"]


class Notice(Model):
    """A notice to show the caller now.

    Either one an admin wrote, or a system notice (storage, balance).
    """

    # A system notice has a name that carries its level (storage-90, storage-full,
    # credits-negative).
    id: str
    kind: NoticeKind
    title: str
    body: str
    placement: NoticePlacement  # always banner for a system notice
    link_url: str | None  # https://, or a path inside the console (starting with /)
    link_label: str | None
    dismissible: bool  # false: the banner cannot be closed (a blocked state: storage is full)
    created_by: PersonRef | None  # null when Sergo itself issued it
    starts_at: str | None


class NoticeList(Model):
    items: list[Notice]


class AdminNotice(Model):
    id: str
    kind: NoticeKind
    title: str
    body: str
    placement: NoticePlacement
    audience: Literal["all", "admins"]
    link_url: str | None
    link_label: str | None
    starts_at: str
    ends_at: str | None  # null: until it is deleted
    created_by: PersonRef | None
    created_at: str


class AdminNoticeList(Model):
    items: list[AdminNotice]
