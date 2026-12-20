"""The product has one version, so a release names every part it ships at once."""

import json
from pathlib import Path

import tomllib

from sergo.core import VERSION

ROOT = Path(__file__).resolve().parents[3]
PYPROJECTS = ["apps/api", "packages/search", "packages/processor", "apps/processor-baseline",
              "apps/processor-libreoffice"]


def test_every_part_carries_the_same_version():
    found = {p: tomllib.loads((ROOT / p / "pyproject.toml").read_text())["project"]["version"]
             for p in PYPROJECTS}
    found["apps/console"] = json.loads((ROOT / "apps/console/package.json").read_text())["version"]
    assert set(found.values()) == {VERSION}, found
