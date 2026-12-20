"""How list_documents marks documents that search cannot find yet."""

import pytest

from sergo.mcp_surface import search_state


def doc(indexed: bool, status: str, chunks: int) -> dict:
    return {"indexed": indexed, "processing": {"status": status}, "chunk_count": chunks}


@pytest.mark.parametrize("d, marks", [
    # Searchable: nothing to mark
    (doc(True, "succeeded", 5), {}),
    # A job on the way: it will appear soon
    (doc(False, "queued", 0), {"indexed": False, "processing": "queued"}),
    (doc(False, "running", 0), {"indexed": False, "processing": "running"}),
    # Processed, the index has yet to take the chunks: soon as well
    (doc(False, "succeeded", 5), {"indexed": False, "processing": "indexing"}),
    # Reprocessing over chunks that are not in the index yet: the job is what to report
    (doc(False, "running", 5), {"indexed": False, "processing": "running"}),
    # Never processed, failed, or no text (a scanned PDF read by Basic): a person has to act
    (doc(False, "none", 0), {"indexed": False}),
    (doc(False, "failed", 0), {"indexed": False}),
    (doc(False, "succeeded", 0), {"indexed": False}),
])
def test_search_state(d, marks):
    assert search_state(d) == marks
