"""Sealing of provider keys. The API seals a key before storing it in the database, and processors
that call a model open it with the same master key.

The master key is a file outside the database (SERGO_SECRET_KEY_FILE, default
/secrets/master.key). Only the API and the processors that call a model mount its volume. A
processor that parses untrusted files can read the database but cannot open the keys. The API
creates the file on startup if it is missing. If the file is lost, every sealed key has to be
entered again.
"""

import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


class NoMasterKey(Exception):
    """The master key file is missing, or it cannot open this key. An admin has to enter the
    provider key again."""


def _path() -> Path:
    return Path(os.environ.get("SERGO_SECRET_KEY_FILE", "/secrets/master.key"))


def ensure_key() -> None:
    """Creates the master key if there is none. Called when the API starts. An existing key is
    never replaced: that would make every sealed key unusable."""
    path = _path()
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(Fernet.generate_key())


def _fernet() -> Fernet:
    try:
        return Fernet(_path().read_bytes().strip())
    except FileNotFoundError:
        raise NoMasterKey(f"No master key at {_path()}") from None


def seal(plain: str) -> str:
    return _fernet().encrypt(plain.encode()).decode()


def unseal(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        raise NoMasterKey("The key was sealed with a different master key") from None


def hint(plain: str) -> str:
    """How a key appears on the admin screen: the first and last four characters, or nothing at
    all for a short key."""
    return f"{plain[:4]}····{plain[-4:]}" if len(plain) > 12 else "····"
