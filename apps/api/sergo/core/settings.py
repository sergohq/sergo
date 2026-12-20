"""Install settings: the values edited under Admin › Settings. Environment variables are the
defaults, and an edited value wins.

With environment variables alone, a change would mean editing compose and restarting. So the
"install" row of the `settings` table holds only the edited fields, and reading overlays them on
the environment variables. Clearing an edited field falls back to the environment variable.
"""

import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from . import config, mail

KEY = "install"

# field → (default, allowed values or (min, max))
FIELDS: dict[str, tuple[Any, Any]] = {
    "signup": (config.SIGNUP, config.SIGNUP_MODES),
    # Has no effect without mail, even when on (confirms_email)
    "verify_email": (config.VERIFY_EMAIL, (False, True)),
    # Without mail, sign-in uses the password even when this is email (signs_in_by_email)
    "sign_in": (config.SIGN_IN, config.SIGN_IN_MODES),
    "require_name": (config.REQUIRE_NAME, (False, True)),
    "people_search": (config.PEOPLE_SEARCH, config.PEOPLE_SEARCH_MODES),
    "session_hours": (config.SESSION_TTL_HOURS, (1, 24 * 30)),
    # The console's nginx accepts up to 1g, so the file limit goes up to 1000 MB. For the storage
    # total, 0 means no limit
    "max_file_mb": (config.MAX_FILE_MB, (1, 1000)),
    "user_storage_mb": (config.USER_STORAGE_MB, (0, 10_000_000)),
    "original_on_demand": (config.ORIGINAL_ON_DEMAND, (False, True)),
    "trash_days": (config.TRASH_RETENTION_DAYS, (1, 3650)),
    "audit_days": (config.AUDIT_RETENTION_DAYS, (0, 36500)),  # 0 = forever
    "credit_unit": (config.CREDIT_UNIT, config.CREDIT_UNITS),
    "margin_percent": (config.CREDIT_MARGIN, (0, 500)),  # % added to the model cost
    "signup_credit": (config.SIGNUP_CREDIT, (0, 1000)),  # in credit_unit
}


def confirms_email(values: dict[str, Any]) -> bool:
    """Says whether sign-up confirms the email: the setting is on and mail can be sent."""
    return values["verify_email"] and mail.enabled()


def signs_in_by_email(values: dict[str, Any]) -> bool:
    """Says whether sign-in is by email code: the setting is email and mail can be sent.

    Otherwise it is by password.
    """
    return values["sign_in"] == "email" and mail.enabled()


def defaults() -> dict[str, Any]:
    return {k: d for k, (d, _) in FIELDS.items()}


async def stored(conn: AsyncConnection) -> dict[str, Any]:
    row = (await conn.execute(text("SELECT value FROM settings WHERE key = :k"), {"k": KEY})).first()
    return {k: v for k, v in (row[0] if row else {}).items() if k in FIELDS}


async def current(conn: AsyncConnection) -> dict[str, Any]:
    return {**defaults(), **await stored(conn)}


def check(field: str, value: Any) -> str | None:
    """Returns why a value is wrong, or None when it is valid."""
    if field not in FIELDS:
        return f"No setting named {field}"
    default, allowed = FIELDS[field]
    if isinstance(default, bool):
        return None if isinstance(value, bool) else f"{field} is true or false"
    if isinstance(default, float):
        lo, hi = allowed
        ok = isinstance(value, int | float) and not isinstance(value, bool) and lo <= value <= hi
        return None if ok else f"{field} is a number from {lo} to {hi}"
    if isinstance(default, int):
        lo, hi = allowed
        ok = isinstance(value, int) and not isinstance(value, bool) and lo <= value <= hi
        return None if ok else f"{field} is a whole number from {lo} to {hi}"
    return None if value in allowed else f"{field} is one of {', '.join(allowed)}"


async def save(conn: AsyncConnection, changes: dict[str, Any]) -> dict[str, tuple[Any, Any]]:
    """Stores the given fields only. None clears a field, back to the environment variable.

    Returns the changed fields as field → (before, after).
    """
    before = await current(conn)
    kept = await stored(conn)
    for k, v in changes.items():
        if v is None:
            kept.pop(k, None)
        else:
            kept[k] = v
    await conn.execute(text(
        "INSERT INTO settings (key, value) VALUES (:k, CAST(:v AS jsonb)) "
        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"
    ), {"k": KEY, "v": json.dumps(kept)})
    after = {**defaults(), **kept}
    return {k: (before[k], after[k]) for k in FIELDS if before[k] != after[k]}
