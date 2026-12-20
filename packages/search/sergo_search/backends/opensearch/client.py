"""Connects to the OpenSearch cluster. The cluster address is not part of the fingerprint.

Like an embedder endpoint, the address says how to call, not what the result is. Moving the
cluster does not change what is in the index, so the address comes from outside the index
definition. The host application passes it through Runtime.use_opensearch. Without that it is
read from the environment variable. Runtime creates a single client and reuses it.
"""

import os

from opensearchpy import AsyncOpenSearch

DEFAULT_URL = "http://127.0.0.1:9200"
URL_ENV = "SEARCH_OPENSEARCH_URL"

# A query takes a few seconds at most. Kept short so that one stuck query does not wait for the
# limit meant for index operations (ADMIN_TIMEOUT)
SEARCH_TIMEOUT = 30
# A bulk batch, index creation or a settings change can take long, so those requests pass this
# value explicitly
ADMIN_TIMEOUT = 300


def url() -> str:
    # Some callers, such as compose, pass an empty value, so empty falls back to the default
    return os.environ.get(URL_ENV) or DEFAULT_URL


def connect(
    address: str | None = None, http_auth: tuple[str, str] | None = None
) -> AsyncOpenSearch:
    """Creates a client for address, or for the address from the environment when it is None.

    http_auth is a (user, password) pair for basic auth.
    """
    # Retries connection errors only. Retrying timeouts too would make a stuck query wait
    # several times the limit
    return AsyncOpenSearch(
        hosts=[address or url()],
        http_auth=http_auth,
        timeout=SEARCH_TIMEOUT,
        max_retries=3,
        retry_on_timeout=False,
    )
