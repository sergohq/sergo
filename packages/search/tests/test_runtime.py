"""Checks the Runtime: the engine options it sets and the OpenSearch address it uses."""

import asyncio

from sergo_search.runtime import Runtime


def test_runtime_engine_hides_bind_parameters():
    async def go() -> tuple[bool, bool]:
        dsn = "postgresql+psycopg://u:p@127.0.0.1:1/x"
        async with Runtime.open(dsn) as rt:
            hidden = rt.db.sync_engine.hide_parameters
        async with Runtime.open(dsn, hide_parameters=False) as rt:
            shown = not rt.db.sync_engine.hide_parameters
        return hidden, shown

    assert asyncio.run(go()) == (True, True)


def test_use_opensearch_replaces_the_address_from_the_environment(monkeypatch):
    monkeypatch.setenv("SEARCH_OPENSEARCH_URL", "http://from-env:9200")

    async def go() -> tuple:
        async with Runtime.open("postgresql+psycopg://u:p@127.0.0.1:1/x") as rt:
            first = rt.opensearch.transport.hosts[0]
            rt.search_pipelines.add("hybrid_x")
            await rt.use_opensearch("https://os.example.com:9201", ("reader", "s3cret"))
            second = rt.opensearch.transport.hosts[0]
            auth = rt.opensearch.transport.kwargs.get("http_auth")
            pipelines = set(rt.search_pipelines)
            await rt.use_opensearch(None)
            third = rt.opensearch.transport.hosts[0]
        return first, second, auth, pipelines, third

    first, second, auth, pipelines, third = asyncio.run(go())
    assert first["host"] == "from-env"
    assert (second["host"], second["port"], second["use_ssl"]) == ("os.example.com", 9201, True)
    assert auth == ("reader", "s3cret")
    # Search pipelines belong to a cluster, so after an address change they are put on the new
    # cluster again
    assert pipelines == set()
    assert third["host"] == "from-env"
