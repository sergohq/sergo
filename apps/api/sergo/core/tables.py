"""Schema of the tables the api owns, in SQLAlchemy Core (no ORM).

The search and processor tables are defined in their packages (sergo_search, sergo_processor),
and migrations/env.py combines the three into one database for migrations. Each table has one
owner that writes it. Build SQL from the Table objects imported from here, and from a table that
is not yours read only the columns in its read contract.
"""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

metadata = MetaData()

users = Table(
    "users",
    metadata,
    Column("id", Text, primary_key=True),
    Column("username", Text, nullable=False, unique=True),
    # NULL: signs in with email codes only. Setting a password in Account allows both.
    Column("password_hash", Text, nullable=True),
    # Signed in with a password someone else set. Until a new one is set, only /me, changing the
    # password and signing out work (routes/deps.py). Today only a password made up by
    # `sergo.users set-password --random` sets it.
    Column("password_change_required", Boolean, nullable=False, server_default="false"),
    Column("name", Text, nullable=False),
    Column("title", Text, nullable=True),
    Column("role", Text, nullable=False),
    # pending: waiting for sign-up approval. active. deactivated: the person left. Only active
    # counts for sign-in, sessions and being a manager. When someone was approved or deactivated
    # is in the audit log.
    Column("status", Text, nullable=False, server_default="active"),
    # The person's last choices: {"processing": {"preset", "model"}}. Overwritten when they
    # approve processing.
    Column("preferences", JSONB, nullable=False, server_default="{}"),
    # When the person agreed to get important updates by email, NULL if they did not. Consent is
    # stored as a time, so that "when did they agree" can be answered.
    Column("subscribed_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    # Last sign-in. Kept here because sessions are deleted on deactivation, on a new password
    # and on expiry.
    Column("last_signed_in_at", DateTime(timezone=True), nullable=True),
    CheckConstraint("role IN ('admin', 'user')", name="ck_users_role"),
    CheckConstraint("status IN ('pending', 'active', 'deactivated')", name="ck_users_status"),
)

sessions = Table(
    "sessions",
    metadata,
    # As with keys, the token itself is never stored, only its hash.
    Column("token_hash", Text, primary_key=True),
    Column("user_id", Text, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("expires_at", DateTime(timezone=True), nullable=False),
)

# Four tables below (signup_confirmations, email_codes, oauth_states, password_resets) hold
# single-use tokens. Like sessions they keep only a hash, and housekeeping deletes expired rows.

# A sign-up whose email address is not confirmed yet. The users row is created after
# confirmation. It is kept apart because it is not an account yet: in users, someone could sign
# up with another person's address and block that username, and every manager list and status
# check would have to filter these rows out.
signup_confirmations = Table(
    "signup_confirmations",
    metadata,
    Column("token_hash", Text, primary_key=True),
    # One per address: signing up again replaces the row (whoever came first may not own the
    # address). For the same reason no password or mail preference is stored here: the person who
    # opens the link sets them.
    Column("username", Text, nullable=False, unique=True),
    Column("name", Text, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("expires_at", DateTime(timezone=True), nullable=False),
)

# Sign-in by email code. One mail carries a 6-digit code and a link, and using either once
# deletes the row. Addresses without an account are kept here too: a correct code creates the
# account then, for the same reason as signup_confirmations.
email_codes = Table(
    "email_codes",
    metadata,
    # One per address: a new request invalidates the earlier code and link.
    Column("email", Text, primary_key=True),
    Column("code_hash", Text, nullable=False),
    Column("token_hash", Text, nullable=False, unique=True),
    # Wrong codes entered so far. At the limit the row is deleted, which ends the code: six
    # digits must not be open to guessing.
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("expires_at", DateTime(timezone=True), nullable=False),
)

# People linked through GitHub or Google sign-in, found by the provider's stable id (subject).
# An email address can change, so it is compared only when the link is first made.
user_identities = Table(
    "user_identities",
    metadata,
    Column("provider", Text, primary_key=True),
    Column("subject", Text, primary_key=True),
    Column("user_id", Text, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    # The email the provider vouched for when the link was made: a record of what linked them.
    Column("email", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    # Last sign-in through this provider. Same word as users.last_signed_in_at.
    Column("last_signed_in_at", DateTime(timezone=True), nullable=True),
    CheckConstraint("provider IN ('github', 'google')", name="ck_user_identities_provider"),
)

# A sign-in sent off to a provider. On return the state is compared, and the row is deleted
# after one use. The state itself lives only in a cookie of the same browser.
oauth_states = Table(
    "oauth_states",
    metadata,
    Column("state_hash", Text, primary_key=True),
    Column("provider", Text, nullable=False),
    # The console path to go to after sign-in, so that someone whose session ended returns to
    # where they were.
    Column("next_path", Text, nullable=True),
    # The updates-by-email checkbox of the sign-up screen. Used only when this sign-in creates
    # the account.
    Column("subscribed", Boolean, nullable=False, server_default="false"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    CheckConstraint("provider IN ('github', 'google')", name="ck_oauth_states_provider"),
)

password_resets = Table(
    "password_resets",
    metadata,
    Column("token_hash", Text, primary_key=True),
    # One per person: a new request invalidates the earlier link.
    Column("user_id", Text, ForeignKey("users.id", ondelete="CASCADE"), nullable=False,
           unique=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("expires_at", DateTime(timezone=True), nullable=False),
)

folders = Table(
    "folders",
    metadata,
    Column("id", Text, primary_key=True),
    Column("name", Text, nullable=False),
    Column("parent_id", Text, ForeignKey("folders.id", ondelete="CASCADE"), nullable=True),
    Column("personal", Boolean, nullable=False, server_default="false"),
    Column("synced", Boolean, nullable=False, server_default="false"),
    Column("created_by", Text, ForeignKey("users.id"), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    # Trash. Set only on the top folder that was trashed. Folders under it are judged by their
    # ancestors, and the documents that were live inside are tied to this folder by
    # deleted_with_folder_id: they are deleted with it and come back with it.
    Column("deleted_by", Text, nullable=True),
    Column("deleted_at", DateTime(timezone=True), nullable=True),
    # One of each name in a place, ignoring case and leaving out what is in Trash
    # (sergo/names.py).
    Index("ux_folders_name_in_parent", "parent_id", text("lower(name)"), unique=True,
          postgresql_where=text("deleted_at IS NULL AND parent_id IS NOT NULL")),
)

# Only direct grants are stored. Effective managers (inherited ones included) are computed at
# query time (scope.py).
folder_managers = Table(
    "folder_managers",
    metadata,
    Column("folder_id", Text, ForeignKey("folders.id", ondelete="CASCADE"), primary_key=True),
    Column("kind", Text, primary_key=True),  # "user" only: the place where groups would be added
    Column("principal_id", Text, primary_key=True),
    Column("added_by", Text, nullable=False),
    Column("added_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("kind IN ('user')", name="ck_folder_managers_kind"),
)

documents = Table(
    "documents",
    metadata,
    Column("id", Text, primary_key=True),
    Column("folder_id", Text, ForeignKey("folders.id", ondelete="CASCADE"), nullable=False),
    Column("name", Text, nullable=False),
    Column("original_path", Text, nullable=False),
    Column("content_type", Text, nullable=True),
    Column("size_bytes", BigInteger, nullable=True),
    Column("uploaded_by", Text, ForeignKey("users.id"), nullable=False),
    Column("uploaded_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    # Trash: a mark, not a deletion. The document leaves search results at once, and
    # housekeeping deletes it for good after the retention period.
    Column("deleted_by", Text, nullable=True),
    Column("deleted_at", DateTime(timezone=True), nullable=True),
    # The folder it was trashed with, if it went as part of a folder. The Trash list then shows
    # one row for the folder, and the document comes back with the folder.
    Column("deleted_with_folder_id", Text, nullable=True),
    # One of each name in a folder, ignoring case and leaving out what is in Trash
    # (sergo/names.py).
    Index("ux_documents_name_in_folder", "folder_id", text("lower(name)"), unique=True,
          postgresql_where=text("deleted_at IS NULL")),
    # For the storage total per person, computed on every upload (sergo/uploads.py).
    Index("ix_documents_uploaded_by", "uploaded_by"),
)

# A single file shared directly: managers of that document only, apart from the managers of its
# folder (folder_managers). The grant follows the document when it moves. The person sees and
# can change only that document; folder structure (moving, Trash) belongs to folder managers.
document_managers = Table(
    "document_managers",
    metadata,
    Column("document_id", Text, ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True),
    Column("kind", Text, primary_key=True),  # "user" only: the place where groups would be added
    Column("principal_id", Text, primary_key=True),
    Column("added_by", Text, nullable=False),
    Column("added_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("kind IN ('user')", name="ck_document_managers_kind"),
)

# chunks, embedders, rerankers, index_defs, unsynced_chunks, held_chunks and lexical_stats belong
# to packages/search (sergo_search.tables). processors, processor_instances, processor_jobs,
# processor_job_parts and processor_renditions belong to packages/processor
# (sergo_processor.tables). Each package has its own MetaData, so no FK ties them to the tables
# here. The alembic env.py reads all three MetaData objects.

# Agent key: one key with a name, a description, a scope to read and managers (the key itself
# holds the scope), and one value (secret). The value is replaced by a roll: a new value is
# issued and the old one keeps working until a set time (previous_expires_at). The value itself
# is never stored, only its SHA-256 and a masked form.
agent_keys = Table(
    "agent_keys",
    metadata,
    Column("id", Text, primary_key=True),
    Column("name", Text, nullable=False),
    # What the key is for: the introduction MCP sends to the AI app. Optional.
    Column("description", Text, nullable=True),
    Column("created_by", Text, ForeignKey("users.id"), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    # The current value. Empty after an admin revokes it, until a manager rolls a new one.
    Column("secret_hash", Text, nullable=True, unique=True),
    Column("masked", Text, nullable=True),
    Column("issued_by", Text, ForeignKey("users.id"), nullable=True),
    Column("issued_at", DateTime(timezone=True), nullable=True),
    Column("last_used_at", DateTime(timezone=True), nullable=True),
    # The value before the roll, valid until previous_expires_at.
    Column("previous_secret_hash", Text, nullable=True, unique=True),
    Column("previous_masked", Text, nullable=True),
    Column("previous_expires_at", DateTime(timezone=True), nullable=True),
    Column("previous_last_used_at", DateTime(timezone=True), nullable=True),
)

agent_key_managers = Table(
    "agent_key_managers",
    metadata,
    Column("agent_key_id", Text, ForeignKey("agent_keys.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", Text, ForeignKey("users.id"), primary_key=True),
    Column("added_by", Text, nullable=False),
    Column("added_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

# The scope is a list of folders (subfolders included) plus a list of single documents. It holds
# no condition expressions.
agent_key_scope = Table(
    "agent_key_scope",
    metadata,
    Column("agent_key_id", Text, ForeignKey("agent_keys.id", ondelete="CASCADE"), primary_key=True),
    Column("kind", Text, primary_key=True),
    Column("target_id", Text, primary_key=True),
    Column("added_by", Text, nullable=False),
    Column("added_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("kind IN ('folder', 'document')", name="ck_agent_key_scope_kind"),
)

# Personal key: tied to a person and reads what that person sees (narrowed to folders, the
# intersection). One value, replaced by a roll.
personal_keys = Table(
    "personal_keys",
    metadata,
    Column("id", Text, primary_key=True),
    Column("user_id", Text, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("access", Text, nullable=False),  # read (sgk_u_) or read_write (sgk_uw_)
    Column("folder_ids", ARRAY(Text), nullable=False, server_default=text("'{}'")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("secret_hash", Text, nullable=False, unique=True),
    Column("masked", Text, nullable=False),
    Column("last_used_at", DateTime(timezone=True), nullable=True),
    Column("previous_secret_hash", Text, nullable=True, unique=True),
    Column("previous_masked", Text, nullable=True),
    Column("previous_expires_at", DateTime(timezone=True), nullable=True),
    Column("previous_last_used_at", DateTime(timezone=True), nullable=True),
    CheckConstraint("access IN ('read', 'read_write')", name="ck_personal_keys_access"),
)

# Install settings: values that apply to the whole install.
settings = Table(
    "settings",
    metadata,
    Column("key", Text, primary_key=True),
    Column("value", JSONB, nullable=False),
)

# Processing presets: what a person picks in the processing dialog. Whether processing is paid is
# decided not by the preset but by the processor a rule points to (processors.uses_model).
# The presets the install suggests (basic, standard-ai) are in code (sergo.preset_defaults), and
# this table holds only what an admin changed: the row of such a preset has values in the changed
# columns only (NULL follows the default), and removed means an admin deleted it. A preset made
# by an admin is a row with every column filled.
processing_presets = Table(
    "processing_presets",
    metadata,
    Column("id", Text, primary_key=True),
    Column("name", Text, nullable=True),
    Column("description", Text, nullable=True),
    # Order in the processing dialog and on the admin screen.
    Column("position", Integer, nullable=True),
    # off: nobody can use it. admins: only admins see it and approve with it (to try a new preset
    # out of sight). all: everyone.
    Column("availability", Text, nullable=True),
    Column("removed", Boolean, nullable=False, server_default=text("false")),
    CheckConstraint("availability IN ('off', 'admins', 'all')", name="ck_processing_presets_availability"),
)

# Preset rules: which processor reads a format in a preset, and with what options. One row per
# (preset, format), so the PK guarantees a format is never in two rules. The screen groups the
# formats that share the same processing into one row.
# For a preset the install suggests, only the formats that differ from the defaults have rows: a
# row wins over the default, and removed means an admin took that format out (so an upgrade does
# not bring it back). No FK: a suggested preset may have no row in processing_presets.
processing_preset_rules = Table(
    "processing_preset_rules",
    metadata,
    Column("preset_id", Text, primary_key=True),
    Column("format", Text, primary_key=True),
    # The reading processor (processors.id). No FK: a processors row exists only after its
    # container has started. Checked on save. NULL on a removed row.
    Column("processor_id", Text, nullable=True),
    # The format to read. NULL: the original. Otherwise the rendition in that format (the system
    # picks the converter).
    Column("read_as", Text, nullable=True),
    # Only the values laid over the processor's defaults. Validated on save against the
    # processor's options_schema.
    Column("options", JSONB, nullable=False, server_default="{}"),
    Column("removed", Boolean, nullable=False, server_default=text("false")),
)

# Model providers: an admin adds one in the console by picking its kind. The API key is stored
# sealed (sergo_processor.sealed): the master key is a file outside the DB, so reading the DB
# alone cannot open it.
model_providers = Table(
    "model_providers",
    metadata,
    Column("id", Text, primary_key=True),
    Column("name", Text, nullable=False),
    # openai, anthropic, gemini, openai-compatible, cohere or tei. The kind decides the input
    # fields on the screen and the adapter (ai_models.KINDS).
    Column("kind", Text, nullable=False),
    # NULL: the default address of that API. In-house serving and OpenAI-compatible servers
    # differ only here.
    Column("endpoint", Text, nullable=True),
    # Whether document content leaves the install. A new provider defaults to external, the
    # safer side to be wrong on.
    Column("external", Boolean, nullable=False, server_default=text("true")),
    # The sealed key, never shown again. An OpenAI-compatible server may have none.
    Column("api_key", Text, nullable=True),
    # The masked value shown on screen (first and last four), as `masked` in the key tables.
    Column("masked", Text, nullable=True),
)

# Models, registered by an admin. Prices are per 1M tokens in the install's unit. Processors that
# use a model send pages, so only vision models are picked for them.
models = Table(
    "models",
    metadata,
    Column("id", Text, primary_key=True),
    Column("provider_id", Text, ForeignKey("model_providers.id"), nullable=False),
    Column("name", Text, nullable=False),
    # The provider's name for the model (claude-sonnet-5-5, gpt-…): provider_model in REST.
    Column("provider_model", Text, nullable=False),
    # Cost per 1M tokens, in micros (millionths) of the display unit. The price charged is this
    # plus the margin.
    Column("input_cost", BigInteger, nullable=False, server_default="0"),
    Column("output_cost", BigInteger, nullable=False, server_default="0"),
    # The margin (%) for this model in place of the install's margin_percent. NULL: the
    # install's value.
    Column("margin_percent", Integer, nullable=True),
    # How many jobs may run on this model at once, enforced by claim. One job sends its pages one
    # after another. The real ceiling is the io pool of the baseline processor (16 slots).
    Column("max_concurrency", Integer, nullable=False, server_default="8"),
    # How long to wait after a 429 that has no retry-after.
    Column("retry_seconds", Integer, nullable=False, server_default="30"),
    Column("vision", Boolean, nullable=False, server_default=text("true")),
    Column("enabled", Boolean, nullable=False, server_default=text("true")),
    # The model the processing dialog preselects when the person has no last choice. At most
    # one.
    Column("is_default", Boolean, nullable=False, server_default=text("false")),
    Index("ux_models_default", "is_default", unique=True, postgresql_where=text("is_default")),
)

# Tokens per page entered by an admin, for each (model, processor): the manual value of an
# estimate. An estimate looks at measurements first (processor_job_parts), then here, then at
# processors.default_*_per_page.
processing_estimates = Table(
    "processing_estimates",
    metadata,
    Column("model_id", Text, ForeignKey("models.id", ondelete="CASCADE"), primary_key=True),
    Column("processor_id", Text, primary_key=True),
    Column("input_tokens_per_page", Integer, nullable=False),
    Column("output_tokens_per_page", Integer, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

# Credits: one row per person. What can be spent is balance - reserved. Amounts are micros of the
# display unit. Approving, settling and granting lock this row FOR UPDATE. It is a cache of the
# sums in the ledger (credit_entries).
credit_accounts = Table(
    "credit_accounts",
    metadata,
    Column("user_id", Text, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("balance", BigInteger, nullable=False, server_default="0"),
    Column("reserved", BigInteger, nullable=False, server_default="0"),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

# The ledger, append-only: one row in the same transaction as every change to an account row.
# kind: grant, revoke, adjust (by an admin), reserve (on approval), settle (charge what was
# actually used and release the reservation).
credit_entries = Table(
    "credit_entries",
    metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    Column("user_id", Text, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("kind", Text, nullable=False),
    Column("delta_balance", BigInteger, nullable=False, server_default="0"),
    Column("delta_reserved", BigInteger, nullable=False, server_default="0"),
    Column("job_id", BigInteger, nullable=True),
    Column("document_id", Text, nullable=True),
    # Who granted, adjusted or approved (users.id) and their name at the time. Both NULL for a
    # settle (the system).
    Column("actor_id", Text, nullable=True),
    Column("actor", Text, nullable=True),
    Column("note", Text, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Index("ix_credit_entries_user", "user_id", text("id DESC")),
    CheckConstraint("kind IN ('grant', 'revoke', 'adjust', 'reserve', 'settle')", name="ck_credit_entries_kind"),
)

# A file uploaded with an API key and a preset whose rule uses a model. Once it is measured, it
# is approved if the estimate is within max_credits and the balance covers it.
# measuring → approved | rejected. The document screen shows the reason.
deferred_approvals = Table(
    "deferred_approvals",
    metadata,
    Column("document_id", Text, ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True),
    # The uploader. Once approved, the job is charged to them (same word as
    # processor_jobs.billed_to).
    Column("billed_to", Text, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("preset_id", Text, nullable=False),
    Column("model_id", Text, nullable=False),
    Column("max_credits", BigInteger, nullable=False),  # micro
    # measuring: waiting to be measured. approved. rejected (see reason and estimate).
    Column("status", Text, nullable=False, server_default="measuring"),
    Column("reason", Text, nullable=True),
    Column("estimate", BigInteger, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("decided_at", DateTime(timezone=True), nullable=True),
    CheckConstraint("status IN ('measuring', 'approved', 'rejected')",
                    name="ck_deferred_approvals_status"),
)

# Notices: written by an admin and shown by the console as a popup after sign-in or a banner
# above the document list. Read and dismissed states live only in the browser. System notices
# such as storage and balance are not stored here: they are computed from the current state
# (sergo.notices).
notices = Table(
    "notices",
    metadata,
    Column("id", Text, primary_key=True),
    Column("title", Text, nullable=False),
    Column("body", Text, nullable=False, server_default=""),
    # info: news and guidance. warning: something has stopped or needs doing.
    Column("kind", Text, nullable=False, server_default="info"),
    # popup: once, in a dialog after sign-in. banner: above the document list. both.
    Column("placement", Text, nullable=False, server_default="both"),
    Column("audience", Text, nullable=False, server_default="all"),
    Column("link_url", Text, nullable=True),
    Column("link_label", Text, nullable=True),
    Column("starts_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("ends_at", DateTime(timezone=True), nullable=True),
    Column("created_by", Text, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("kind IN ('info', 'warning')", name="ck_notices_kind"),
    CheckConstraint("placement IN ('popup', 'banner', 'both')", name="ck_notices_placement"),
    CheckConstraint("audience IN ('all', 'admins')", name="ck_notices_audience"),
)

# Feedback: thumbs up or down on a search result. No screen reads it; it only leaves through
# GET /admin/feedback/export, and turning it into a dataset happens elsewhere.
# document_id has no FK: the signal stays when the document is deleted (shown as a dead anchor).
feedback = Table(
    "feedback",
    metadata,
    Column("id", Text, primary_key=True),
    Column("query", Text, nullable=False),
    Column("document_id", Text, nullable=True),
    Column("document_name", Text, nullable=True),
    Column("quote", Text, nullable=True),
    Column("page", Integer, nullable=True),
    Column("verdict", Text, nullable=False),
    # What that search ran with, to reproduce why the result came out as it did. settings_fp is
    # the settings fingerprint of the index definition at the time (IndexDef.settings_fp in
    # sergo_search).
    Column("ranking", JSONB, nullable=True),
    Column("settings_fp", Text, nullable=True),
    Column("created_by", Text, ForeignKey("users.id"), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("verdict IN ('up', 'down')", name="ck_feedback_verdict"),
)

# Audit log: the point of enforcement is the point of record (enforcement.py).
audit_log = Table(
    "audit_log",
    metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    # Who acted: users.id for a person, agent_keys.id or personal_keys.id for a key (told apart
    # by the prefix of actor), NULL for the system. actor is the name at the time (the masked
    # value for a key). Names are not unique and can change, so the id is stored with it.
    Column("actor_id", Text, nullable=True),
    Column("actor", Text, nullable=False),
    Column("action", Text, nullable=False),
    Column("target", Text, nullable=False),
    # X-Sergo-End-User: not verified, not used for permissions, only logged.
    Column("end_user", Text, nullable=True),
    # The same event in machine-readable form: target is one line for people, and values are
    # hard to get back out of it. Only search fills it today (query, results, limit, index,
    # settings_fp …).
    Column("detail", JSONB, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)
