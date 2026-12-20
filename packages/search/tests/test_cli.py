"""Checks how the CLI reads a --config file."""

import pytest

from sergo_search.errors import ConfigError

# The CLI is an extra, so the module is missing from an install without typer
read_config = pytest.importorskip("sergo_search.cli.common").read_config


def test_read_config_returns_the_object_and_nothing_without_a_file(tmp_path):
    path = tmp_path / "e.json"
    path.write_text('{"api": "tei", "dim": 8}')
    assert read_config(path, allowed={"api", "dim"}, required=("api",)) == {"api": "tei", "dim": 8}
    assert read_config(None, allowed={"api"}) == {}


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("{", "invalid JSON"),
        ("[1]", "expected a JSON object"),
        ('{"api": "tei", "dims": 8, "apis": 1}', "unknown keys apis, dims"),
        ('{"dim": 8}', "missing keys api, endpoint"),
    ],
)
def test_read_config_rejects(tmp_path, content, message):
    path = tmp_path / "e.json"
    path.write_text(content)
    with pytest.raises(ConfigError, match=message):
        read_config(path, allowed={"api", "endpoint", "dim"}, required=("api", "endpoint"))
