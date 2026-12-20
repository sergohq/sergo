"""Admin: users, everyone's keys, browsing folders, install settings, the audit log."""

from typing import Any, Literal

from .base import Model, PersonRef, Ref, Role, UserStatus
from .documents import Processing
from .folders import FolderRef, Manager
from .keys import PreviousValue, ScopeItem


class AuditEntry(Model):
    id: int
    created_at: str
    actor: str
    # When actor is a key, whose key it is: the agent name, or "<person>'s personal key". None
    # for a revoked key.
    key_name: str | None = None
    action: str
    target: str
    # The person the agent named in X-Sergo-End-User. Not verified.
    end_user: str | None = None
    # target in machine-readable form. Only search fills it today (query, results, limit, index,
    # settings_fp …).
    detail: dict[str, Any] | None = None


class AuditPage(Model):
    items: list[AuditEntry]
    total: int  # how many match the filter in all
    next_cursor: str | None  # set when older entries remain: the cursor of the next request


class AdminUser(Model):
    id: str
    username: str
    name: str
    title: str | None
    role: Role
    status: UserStatus
    created_at: str | None = None
    balance: float = 0  # credit balance and reservation (display unit), shown in the Users list
    reserved: float = 0


class AdminUserList(Model):
    items: list[AdminUser]


class AdminUserDetail(AdminUser):
    """The details pane: for each section, one count and what the link to its screen needs."""
    root_id: str | None
    folder_count: int
    document_count: int
    sole_folder_count: int  # folders they alone manage: deactivating leaves these with no manager
    agent_key_count: int  # agent keys they manage
    sole_agent_key_count: int
    personal_key_count: int
    last_signed_in_at: str | None
    subscribed_at: str | None  # when they agreed to updates by email, null if not


class DeactivateResult(Model):
    """The result of deactivating a person. A dry run has the same shape.

    Agent keys they alone managed pass to the admin who runs it. Their folders stay, with no
    manager.
    """

    dry_run: bool
    sole_manager_folders: list[FolderRef]
    sole_manager_agent_keys: list[Ref]
    personal_key_count: int  # personal keys deleted along with it


class AdminPerson(Model):
    """The person a key or folder belongs to. `deactivated` is someone who left."""
    username: str
    name: str
    status: UserStatus


class AdminAgentKey(Model):
    """One agent key row of Admin › Keys. Metadata only: it does not reach document content."""
    id: str
    name: str
    description: str | None = None
    # From agent_key_managers: the same people as AgentKey.managers in the user API.
    managers: list[AdminPerson]
    # One of the managers has left. On deactivation an admin took the key over automatically, or
    # nobody is left.
    manager_left: bool
    read_count: int
    masked: str | None  # None when revoked
    last_used_at: str | None
    created_at: str


class AdminAgentKeyList(Model):
    items: list[AdminAgentKey]


class AdminAgentKeyDetail(AdminAgentKey):
    # The same paths a key gets ("<owner>'s documents/…"), so they do not change with the admin
    # who looks.
    can_read: list[ScopeItem]
    deleted_read_count: int
    issued_by: PersonRef | None
    issued_at: str | None
    previous: PreviousValue | None = None


class AdminPersonalKey(Model):
    id: str
    access: Literal["read", "read_write"]
    masked: str
    owner: AdminPerson
    created_at: str
    last_used_at: str | None


class AdminPersonalKeyList(Model):
    items: list[AdminPersonalKey]


class AdminBrowseFolder(Model):
    id: str
    name: str
    personal: bool
    synced: bool
    owner: AdminPerson | None
    managers: list[Manager]
    folder_count: int
    document_count: int


class AdminCrumb(Model):
    id: str
    name: str


class AdminBrowseDocument(Model):
    """One file row. Metadata only: no preview and no content."""
    id: str
    name: str
    processing: Processing
    chunk_count: int
    shared_with: list[PersonRef]  # people this single file was shared with
    uploaded_by: PersonRef
    uploaded_at: str


class AdminBrowse(Model):
    folder: AdminBrowseFolder | None  # None at the top, where each person's documents are listed
    crumbs: list[AdminCrumb]
    folders: list[AdminBrowseFolder]
    documents: list[AdminBrowseDocument]


class AdminKeyReads(Model):
    id: str
    name: str
    via: Literal["folder", "document"]


class AdminDocument(AdminBrowseDocument):
    folder_id: str
    managers: list[Manager]
    read_by: list[AdminKeyReads]


class HandOverResult(Model):
    folder: Ref  # the new "<name>'s documents" under the recipient's root
    folder_count: int
    document_count: int


class InstallValues(Model):
    signup: Literal["off", "approval", "open"]
    verify_email: bool  # email confirmation at sign-up; applies only when mail is set up
    sign_in: Literal["password", "email"]  # email applies only when mail is set up
    require_name: bool  # whether sign-up requires a name
    people_search: Literal["directory", "exact"]  # exact: whole usernames only (not for admins)
    session_hours: int
    max_file_mb: int  # limit for one file
    # Limit on the total of the originals a person uploaded, Trash included. 0 = none. Admins
    # have no limit.
    user_storage_mb: int
    original_on_demand: bool
    trash_days: int
    audit_days: int
    credit_unit: Literal["$", "₩", "€", "cr"]
    margin_percent: int  # % added to model cost, unless a model sets its own
    signup_credit: float  # credits a new account gets once when it becomes active, in credit_unit


class InstallSettings(Model):
    values: InstallValues
    defaults: InstallValues  # values from the environment: a cleared field returns to them
    changed: list[str]  # fields changed in Admin › Settings
    # Whether mail can be sent (SERGO_SMTP_HOST). Without it verify_email and sign_in=email do
    # not apply.
    mail: bool


class StaleAgentKey(Model):
    id: str
    name: str
    last_used_at: str | None


class Orphans(Model):
    folders: list[FolderRef]  # folders nobody manages
    stale_agent_keys: list[StaleAgentKey]  # agent keys nobody manages
