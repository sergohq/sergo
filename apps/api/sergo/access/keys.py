"""The key format.

sgk_<s|u|uw>_ + a 30-character base62 body + a 6-character base62 CRC32 checksum.
The checksum catches typos. It does not stop forgery: comparing the stored hash does.
"""

import hashlib
import re
import secrets
import zlib

ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
BODY_LEN = 30
CHECK_LEN = 6
KEY_RE = re.compile(r"^sgk_(s|u|uw)_[A-Za-z0-9]{36}$")  # for secret scanners and masking
KINDS = ("sgk_s_", "sgk_u_", "sgk_uw_")


def _b62(n: int, width: int) -> str:
    out = []
    for _ in range(width):
        n, r = divmod(n, 62)
        out.append(ALPHABET[r])
    return "".join(reversed(out))


def checksum(prefix: str, body: str) -> str:
    # Covers the prefix too, so rewriting sgk_s_ as sgk_uw_ fails the check
    return _b62(zlib.crc32(f"{prefix}{body}".encode()), CHECK_LEN)


def generate(prefix: str) -> str:
    assert prefix in KINDS
    body = "".join(secrets.choice(ALPHABET) for _ in range(BODY_LEN))
    return f"{prefix}{body}{checksum(prefix, body)}"


def validate(key: str) -> str | None:
    """Checks the format and the checksum. Returns the prefix, or None for a bad key.

    This filters keys out before anything touches the database.
    """
    m = KEY_RE.match(key)
    if not m:
        return None
    prefix = f"sgk_{m.group(1)}_"
    body, check = key[len(prefix):-CHECK_LEN], key[-CHECK_LEN:]
    return prefix if checksum(prefix, body) == check else None


def sha256(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def mask(key: str) -> str:
    """Masks a key down to its first 4 and last 4 characters. A key is shown only in this form."""
    prefix = key[: key.index("_", 4) + 1]
    body = key[len(prefix):]
    return f"{prefix}{body[:4]}••••••••{key[-4:]}"
