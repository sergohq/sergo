"""The image's pools and DB connections. The command line itself is tested with
sergo_processor.serving."""

from processor_baseline import main

from sergo_processor import serving


def test_every_pool_has_connections():
    assert {pool.name for pool in main.pools()} == set(main.CONNECTIONS)


def test_db_cap_is_what_the_served_pools_need_plus_one():
    pools = main.pools()
    assert serving.db_pool(pools, main.CONNECTIONS) == 6
    assert serving.db_pool(serving.select(pools, ["cpu"]), main.CONNECTIONS) == 3
    assert serving.db_pool(serving.select(pools, ["io"]), main.CONNECTIONS) == 4


def test_serve_with_a_pool_serves_that_pool_only(monkeypatch):
    # What compose runs: python -m processor_baseline.main serve --pool cpu
    served = []

    async def serve(image, pools, db_pool):
        served.append((image, [pool.name for pool in pools], db_pool))

    monkeypatch.setattr(serving, "serve", serve)
    monkeypatch.setattr(serving, "configure_logging", lambda: None)
    main.main(["serve", "--pool", "cpu"])
    main.main(["serve"])
    assert served == [("baseline", ["cpu"], 3), ("baseline", ["cpu", "io"], 6)]
