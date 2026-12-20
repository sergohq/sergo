"""Contract snapshots. The code is the source of truth, and the files in contracts/ are copies
generated from it.

The copies are committed for two reasons: a change to the surface shows up in the diff, and the
console generates its types from them (npm run types). `check` compares the copies with the code
and `write` regenerates them. When they differ, run `write` and review the diff.

mcp.json is what one example key gets: the server info, the instructions and the tool list
(tools/list). Names, descriptions and folders differ per key, so example values stand in for
them. The MCP reference on the public site (`apps/site/…/docs/mcp.md`) is written from this file,
so update it too when this changes.

public-api.json is the public HTTP API reference: only the routes a key can call (public_api.py).
The public site renders the same copy (`apps/site/openapi/public-api.json`), so `write` writes
that too, and skips it in a tree without the site.

errors.json lists every error code under the status it is sent with, read from the ApiError
calls in the source. A caller branches on the code, so adding, renaming or moving one is a
change to the contract and has to show up in a diff.

Run (development):  uv run --package sergo-api python -m sergo.contract_check write
             or  docker compose run --rm --no-deps -v ./contracts:/contracts \
                   -e SERGO_CONTRACT_PATH=/contracts/openapi.json api \
                   python -m sergo.contract_check write
"""

import ast
import json
import os
import sys
from pathlib import Path

import typer

from . import mcp_surface, public_api
from .app import app

cli = typer.Typer(add_completion=False, no_args_is_help=True)

# The example key in mcp.json. It matches the example in the site's MCP reference (public EIA decks)
MCP_EXAMPLE_KEY = {
    "name": "energy-outlooks",
    "description": "EIA's 2023 energy outlook release decks, uploaded as PowerPoint files: the "
                   "International Energy Outlook 2023 (IEO2023, world projections to 2050) and the Annual "
                   "Energy Outlook 2023 (AEO2023, United States projections to 2050)",
    "tops": ["Energy outlooks"],
}


def contract_path() -> Path:
    if os.environ.get("SERGO_CONTRACT_PATH"):
        return Path(os.environ["SERGO_CONTRACT_PATH"])
    return Path(__file__).parents[3] / "contracts" / "openapi.json"


def mcp_path() -> Path:
    return contract_path().with_name("mcp.json")


def public_path() -> Path:
    return contract_path().with_name("public-api.json")


def errors_path() -> Path:
    return contract_path().with_name("errors.json")


def site_public_path() -> Path | None:
    """Returns the copy the public site renders, or None in a tree without the site.

    The site is missing from a release and from the image.
    """
    site = Path(__file__).parents[3] / "apps" / "site"
    return site / "openapi" / "public-api.json" if site.is_dir() else None


def render() -> str:
    # Keys are sorted so every run gives the same bytes. Otherwise check could not compare
    return json.dumps(app.openapi(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def render_public() -> str:
    # Not sorted: the order of groups and routes is the order of the site's sidebar
    return json.dumps(public_api.build(app, app.openapi()), indent=2, ensure_ascii=False) + "\n"


def render_mcp() -> str:
    a = MCP_EXAMPLE_KEY
    ident = mcp_surface.identity(a)
    body = {
        "example_key": {"name": a["name"], "description": a["description"], "folders": a["tops"]},
        # serverInfo and instructions of the initialize result
        "serverInfo": {k: ident[k] for k in ("name", "title", "version", "description")},
        "instructions": ident["instructions"],
        # The tools/list result, in the order of the code. Sorting would differ from the order
        # the model sees
        "tools": [t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in mcp_surface.tools(a)],
    }
    return json.dumps(body, indent=2, ensure_ascii=False) + "\n"


def error_codes() -> dict[str, int]:
    """Returns each error code with its status, from the ApiError calls in the source.

    Raises ValueError when a call does not spell out its status and code, which would hide the
    code from this list, or when one code is sent with two statuses.
    """
    found: dict[str, int] = {}
    problems = []
    package = Path(__file__).parent
    for path in sorted(package.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "ApiError"):
                continue
            where = f"{path.relative_to(package)}:{node.lineno}"
            literal = [a.value for a in node.args[:2] if isinstance(a, ast.Constant)]
            if len(literal) != 2:
                problems.append(f"{where} — write the status and the code as literals")
                continue
            status, code = literal
            if found.setdefault(code, status) != status:
                problems.append(f"{where} — {code} is sent as {status} here and as {found[code]} elsewhere")
    if problems:
        raise ValueError("errors.json can't be built:\n  " + "\n  ".join(problems))
    return found


def render_errors() -> str:
    by_status: dict[str, list[str]] = {}
    for code, status in error_codes().items():
        by_status.setdefault(str(status), []).append(code)
    return json.dumps({s: sorted(by_status[s]) for s in sorted(by_status)}, indent=2) + "\n"


def _snapshots() -> list[tuple[Path, str]]:
    public = render_public()
    out = [(contract_path(), render()), (mcp_path(), render_mcp()), (public_path(), public),
           (errors_path(), render_errors())]
    if site := site_public_path():
        out.append((site, public))
    return out


@cli.command()
def write() -> None:
    """Regenerate the contracts (openapi.json, mcp.json, public-api.json, errors.json) from the code."""
    for path, body in _snapshots():
        path.parent.mkdir(exist_ok=True)
        path.write_text(body, encoding="utf-8")
        print(f"wrote {path}")


@cli.command()
def check() -> None:
    """Fail when a contract is behind the code."""
    stale = False
    for path, body in _snapshots():
        if not path.exists():
            print(f"contract not found: {path} — run `python -m sergo.contract_check write`")
            stale = True
        elif path.read_text(encoding="utf-8") != body:
            print(f"{path} is stale — run `python -m sergo.contract_check write` and review the diff")
            stale = True
        else:
            print(f"{path} matches the code")
    if stale:
        sys.exit(1)


if __name__ == "__main__":
    cli()
