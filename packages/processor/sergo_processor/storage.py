"""File storage: originals and renditions, stored and fetched by key. The API and the processors
use the same Store.

Keys are relative and independent of the backend (`originals/{doc}/{name}`,
`derived/{doc}/document.{format}`), and the database stores only keys. The root (a volume path or a
bucket) comes from settings at run time, so moving to another backend leaves the database as it is.

A Store does three things: put, local (fetch as a local file) and delete_prefix (delete a whole
document). Parsers, PDFium and LibreOffice need a file path, so reading always goes through local.
There are two backends, the file system (FsStore) and an S3-compatible bucket (S3Store).
open_store picks one from the settings.
"""

import os
import shutil
import tempfile
import uuid
from collections.abc import Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Protocol

import boto3
from botocore.exceptions import ClientError

CHUNK = 1024 * 1024


def original_key(document_id: str, filename: str) -> str:
    return f"originals/{document_id}/{filename}"


def derived_key(document_id: str, fmt: str) -> str:
    """One per document and format. Independent of the original's name, so a rename cannot break
    it."""
    return f"derived/{document_id}/document.{fmt}"


def document_prefixes(document_id: str) -> tuple[str, str]:
    """The prefixes that hold every file of one document. Permanent deletion removes both."""
    return f"originals/{document_id}/", f"derived/{document_id}/"


class TooLarge(Exception):
    """put stopped because the stream exceeded `limit`. Nothing of it is left behind."""


class Store(Protocol):
    def put(self, key: str, stream: BinaryIO, *, limit: int | None = None,
            replace: bool = False) -> int:
        """Writes the stream to the key and returns the number of bytes written.

        Without `replace`, an existing key raises FileExistsError, so one upload cannot overwrite
        another's original. Exceeding `limit` (bytes) raises TooLarge and leaves nothing behind.
        Replacing is atomic: a reader never sees a half-written file.
        """
        ...

    def local(self, key: str) -> AbstractContextManager[Path]:
        """The file at the key as a local path. Use it only inside the `with` block and do not
        modify it. A backend that has to download uses a temporary file and deletes it on exit.
        Raises FileNotFoundError when the key does not exist. This is blocking IO: call it through
        to_thread from async code."""
        ...

    def delete_prefix(self, prefix: str) -> None:
        """Deletes every key under the prefix. Does nothing when there are none."""
        ...


def put_file(store: Store, path: Path, key: str) -> None:
    """Stores a local file at the key, replacing what is there. Processors use it to move a result
    from the workdir to its rendition key."""
    with path.open("rb") as f:
        store.put(key, f, replace=True)


def _check_key(key: str) -> None:
    parts = PurePosixPath(key).parts
    if not parts or key.startswith("/") or ".." in parts:
        raise ValueError(f"Not a storage key: {key!r}")


def _check_prefix(prefix: str) -> None:
    # Deletion is always by document directory, so a prefix must end in "/". Otherwise deleting d1
    # would also delete d10.
    if not prefix.endswith("/"):
        raise ValueError(f"Prefix must end with '/': {prefix!r}")
    _check_key(prefix)


def _copy(stream: BinaryIO, out: BinaryIO, limit: int | None, key: str) -> int:
    size = 0
    while chunk := stream.read(CHUNK):
        size += len(chunk)
        if limit is not None and size > limit:
            raise TooLarge(key)
        out.write(chunk)
    return size


class FsStore:
    """One mounted volume. A key is a path relative to `root`."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, key: str) -> Path:
        _check_key(key)
        return self.root / key

    def put(self, key: str, stream: BinaryIO, *, limit: int | None = None,
            replace: bool = False) -> int:
        dest = self._path(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        # A new key is written in place with "xb", which fails if it exists. A replacement is
        # written beside the target and renamed over it.
        target = dest.with_name(f".{dest.name}.{uuid.uuid4().hex}") if replace else dest
        try:
            with target.open("xb") as out:
                size = _copy(stream, out, limit, key)
            if replace:
                target.replace(dest)
        except BaseException:
            target.unlink(missing_ok=True)
            _drop_empty(dest.parent)
            raise
        return size

    @contextmanager
    def local(self, key: str) -> Iterator[Path]:
        path = self._path(key)  # the file on the volume itself, not a copy
        if not path.is_file():
            raise FileNotFoundError(key)
        yield path

    def delete_prefix(self, prefix: str) -> None:
        _check_prefix(prefix)
        shutil.rmtree(self._path(prefix.rstrip("/")), ignore_errors=True)


def _drop_empty(d: Path) -> None:
    try:
        d.rmdir()  # the document directory, only when empty
    except OSError:
        pass


class S3Store:
    """One S3-compatible bucket. A key is the object name. An endpoint, region or access key left
    out falls back to boto3's standard configuration (AWS_* variables, ~/.aws, an IAM role)."""

    def __init__(self, bucket: str, *, endpoint: str | None = None, region: str | None = None,
                 access_key: str | None = None, secret_key: str | None = None) -> None:
        self.bucket = bucket
        self.client = boto3.client("s3", endpoint_url=endpoint, region_name=region,
                                   aws_access_key_id=access_key, aws_secret_access_key=secret_key)

    def put(self, key: str, stream: BinaryIO, *, limit: int | None = None,
            replace: bool = False) -> int:
        _check_key(key)
        # Spool to local disk first, counting bytes, so nothing reaches the bucket when the limit
        # is exceeded. The upload is a single PUT (up to 5 GB).
        with tempfile.TemporaryFile() as spool:
            size = _copy(stream, spool, limit, key)
            spool.seek(0)
            # A new key uses a conditional write (If-None-Match: *), which fails if it exists. A
            # replacement needs nothing more: a PUT is atomic.
            cond = {} if replace else {"IfNoneMatch": "*"}
            try:
                self.client.put_object(Bucket=self.bucket, Key=key, Body=spool, **cond)
            except ClientError as e:
                if _code(e) in ("PreconditionFailed", "ConditionalRequestConflict"):
                    raise FileExistsError(key) from e
                raise
        return size

    @contextmanager
    def local(self, key: str) -> Iterator[Path]:
        _check_key(key)
        with tempfile.TemporaryDirectory(prefix="sergo-") as d:
            # Keep the file name: parsers and LibreOffice tell the format from the extension.
            path = Path(d) / PurePosixPath(key).name
            try:
                self.client.download_file(self.bucket, key, str(path))
            except ClientError as e:
                if _code(e) in ("404", "NoSuchKey"):
                    raise FileNotFoundError(key) from e
                raise
            yield path

    def delete_prefix(self, prefix: str) -> None:
        _check_prefix(prefix)
        pages = self.client.get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket, Prefix=prefix)
        for page in pages:
            # A listing page holds up to 1000 keys, which is also the limit of one delete_objects.
            if objects := [{"Key": o["Key"]} for o in page.get("Contents", [])]:
                res = self.client.delete_objects(
                    Bucket=self.bucket, Delete={"Objects": objects, "Quiet": True})
                if errors := res.get("Errors"):
                    raise OSError(f"S3 delete failed: {errors[0]}")


def _code(e: ClientError) -> str:
    return e.response.get("Error", {}).get("Code", "")


def open_store(env: Mapping[str, str] = os.environ) -> Store:
    """Picks the Store from settings: the bucket in SERGO_S3_BUCKET when set, otherwise the
    directory in SERGO_DATA_DIR (default /data). An empty S3 endpoint, region or access key
    (SERGO_S3_*) falls back to boto3's standard configuration."""
    if bucket := env.get("SERGO_S3_BUCKET"):
        return S3Store(bucket, endpoint=env.get("SERGO_S3_ENDPOINT") or None,
                       region=env.get("SERGO_S3_REGION") or None,
                       access_key=env.get("SERGO_S3_ACCESS_KEY") or None,
                       secret_key=env.get("SERGO_S3_SECRET_KEY") or None)
    return FsStore(Path(env.get("SERGO_DATA_DIR") or "/data"))
