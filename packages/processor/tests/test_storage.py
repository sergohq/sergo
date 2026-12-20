"""The Store contract: the same tests run against every backend. To add a backend, add it to the
params of the `store` fixture.

The s3 tests run only with SERGO_TEST_S3 set (for example
http://sergo:sergo-minio@127.0.0.1:9000, the minio of the compose override). Each test creates a
bucket and deletes it afterwards.
"""

import io
import os
import uuid
from urllib.parse import urlsplit

import pytest

from sergo_processor.storage import FsStore, S3Store, TooLarge, put_file

S3 = os.environ.get("SERGO_TEST_S3")


@pytest.fixture(params=["fs", "s3"])
def store(request, tmp_path):
    if request.param == "fs":
        yield FsStore(tmp_path / "store")
        return
    if not S3:
        pytest.skip("SERGO_TEST_S3 not set")
    u = urlsplit(S3)
    s = S3Store(f"test-{uuid.uuid4().hex[:12]}", endpoint=f"{u.scheme}://{u.hostname}:{u.port}",
                region="us-east-1", access_key=u.username, secret_key=u.password)
    s.client.create_bucket(Bucket=s.bucket)
    yield s
    for page in s.client.get_paginator("list_objects_v2").paginate(Bucket=s.bucket):
        for o in page.get("Contents", []):
            s.client.delete_object(Bucket=s.bucket, Key=o["Key"])
    s.client.delete_bucket(Bucket=s.bucket)


def _read(store, key):
    with store.local(key) as path:
        return path.read_bytes()


def test_put_then_local(store):
    assert store.put("originals/d1/a b.txt", io.BytesIO(b"hello")) == 5
    with store.local("originals/d1/a b.txt") as path:
        assert path.name == "a b.txt"  # parsers and LibreOffice tell the format from the extension
        assert path.read_bytes() == b"hello"


def test_put_does_not_overwrite_unless_asked(store):
    store.put("derived/d1/document.pdf", io.BytesIO(b"one"))
    with pytest.raises(FileExistsError):
        store.put("derived/d1/document.pdf", io.BytesIO(b"two"))
    store.put("derived/d1/document.pdf", io.BytesIO(b"two"), replace=True)
    assert _read(store, "derived/d1/document.pdf") == b"two"


@pytest.mark.parametrize("replace", [False, True])
def test_over_the_limit_leaves_nothing(store, replace):
    with pytest.raises(TooLarge):
        store.put("originals/d1/big.bin", io.BytesIO(b"x" * 10), limit=5, replace=replace)
    with pytest.raises(FileNotFoundError), store.local("originals/d1/big.bin"):
        pass


def test_failed_replace_keeps_the_old_file(store):
    store.put("derived/d1/document.pdf", io.BytesIO(b"old"))
    with pytest.raises(TooLarge):
        store.put("derived/d1/document.pdf", io.BytesIO(b"x" * 10), limit=5, replace=True)
    assert _read(store, "derived/d1/document.pdf") == b"old"


def test_missing_key(store):
    with pytest.raises(FileNotFoundError), store.local("originals/nope/a.pdf"):
        pass


def test_delete_prefix_takes_only_that_document(store):
    for key in ("originals/d1/a.pdf", "derived/d1/document.pdf", "originals/d10/b.pdf"):
        store.put(key, io.BytesIO(b"."))
    store.delete_prefix("originals/d1/")
    store.delete_prefix("derived/d1/")
    store.delete_prefix("derived/never/")
    for key in ("originals/d1/a.pdf", "derived/d1/document.pdf"):
        with pytest.raises(FileNotFoundError), store.local(key):
            pass
    assert _read(store, "originals/d10/b.pdf") == b"."


def test_put_file(store, tmp_path):
    src = tmp_path / "out.pdf"
    src.write_bytes(b"%PDF")
    put_file(store, src, "derived/d1/document.pdf")
    put_file(store, src, "derived/d1/document.pdf")  # reprocessing replaces it
    assert _read(store, "derived/d1/document.pdf") == b"%PDF"


@pytest.mark.parametrize("key", ["/etc/passwd", "originals/../../x", ""])
def test_keys_stay_inside(store, key):
    with pytest.raises(ValueError):
        store.put(key, io.BytesIO(b"."))
