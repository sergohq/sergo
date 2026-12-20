"""The public HTTP API reference: a copy of the OpenAPI schema with only the routes a key can
call (contracts/public-api.json).

The full openapi.json also holds the admin API for the console, and its descriptions come from
docstrings written for people reading the code, so it cannot be published as it is. Instead:
- A route a key can call gets one of the TAGS below and an English summary and description. The
  tag is what selects it
- Fields and parameters only the console uses are marked with CONSOLE_FIELD and left out here
- A model description that contains Korean is treated as an internal docstring and dropped. The
  English descriptions of the fields remain

- Each route lists the error statuses a key can expect from it (`responses=errors(…)`). Anything
  else falls under the `default` response every operation has

build enforces four things. It fails when a route that takes keys (current_principal) is left
without a tag, when a tagged route does not take keys, when a tagged route does not list the
two errors every call with a key can get (401 and 429), or when Korean text remains in the copy.
The public site renders this copy.
"""

import copy
import re
from typing import Any

# Marks a field or parameter only the console uses: Field(json_schema_extra={CONSOLE_FIELD: True})
# or Query(json_schema_extra=…)
CONSOLE_FIELD = "x-sergo-console"

SEARCH, DOCUMENTS, UPLOAD, ACCOUNT = "Search", "Documents", "Upload", "Account"

# What each error status means to a caller with a key. The table in INTRO says the same
ERRORS = {
    401: "The key is wrong, was revoked, or is an old value that has stopped working",
    404: "It doesn't exist, or the key can't read it",
    413: "The file is over the upload limit, or its owner's storage is full",
    422: "The request is wrong — `code` says how",
    429: "Too many requests — wait the number of seconds in `Retry-After`",
}
# Every call with a key can get these, whatever the route
ALWAYS = (401, 429)


def errors(*statuses: int) -> dict[int | str, dict]:
    """Returns the `responses` of a route a key can call: the statuses given, plus ALWAYS."""
    error = {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}}}
    return {status: {"description": ERRORS[status], **error} for status in sorted({*statuses, *ALWAYS})}


# This is also the order of the groups in the site's sidebar
TAGS = [
    {"name": SEARCH, "description": "Search inside the documents the key can read."},
    {"name": DOCUMENTS, "description": "List documents and read their text, pages and files."},
    {"name": UPLOAD, "description": "Upload files with a personal key that can write, and pick how they are "
                                    "processed."},
    {"name": ACCOUNT, "description": "Who the key belongs to, and how much storage its owner uses."},
]

# Reading order in the sidebar: routes appear in this order within their group. A route missing
# here goes to the end of its group
ORDER = [
    "POST /v1/search",
    "GET /v1/documents", "GET /v1/documents/{document_id}", "GET /v1/documents/{document_id}/chunks",
    "GET /v1/documents/{document_id}/pages/{page}", "GET /v1/documents/{document_id}/original",
    "GET /v1/documents/{document_id}/renditions/{format}", "GET /v1/documents/{document_id}/renditions/{format}/file",
    "GET /v1/documents/{document_id}/managers",
    "POST /v1/documents", "GET /v1/presets", "GET /v1/models",
    "GET /v1/me", "GET /v1/me/storage",
]

# Routes that take keys but then let only people in. Not published
PEOPLE_ONLY = {("POST", "/v1/documents/{document_id}/renditions/{format}")}

INTRO = """\
The HTTP API of a Sergo install. Call it with an agent key or a personal key, made under **Agent keys** in \
the console. Agent keys also work over MCP.

## Address

Paths start at the address of your console: `https://sergo.example.com/v1/search`.

## Keys

Send the key with every call, in the `Authorization` header:

```
Authorization: Bearer sgk_s_…
```

- An agent key (`sgk_s_…`) reads the folders and files it was given.
- A personal key reads what its owner can read. `sgk_u_…` only reads; `sgk_uw_…` can also upload.

A call sees only what its key can read. Anything else answers 404, the same as something that doesn't \
exist.

## Who is asking

If your agent answers other people, add `X-Sergo-End-User: <their name or id>`. It is written to the \
audit log and changes nothing else.

## Errors

Errors are JSON with a `code` and a `message`:

```json
{"code": "unknown_key", "message": "No such key"}
```

| Status | Meaning |
|---|---|
| 401 | The key is wrong, was revoked, or is an old value that has stopped working. |
| 404 | It doesn't exist, or the key can't read it. |
| 413 | The file is over the upload limit, or its owner's storage is full. |
| 422 | The request is wrong. `code` says how, such as `read_only_key` or `invalid_request`. |
| 429 | Too many requests. Wait the number of seconds in `Retry-After`. |

Branch on `code`, not on `message`: the wording of a message can change.
"""

HANGUL = re.compile(r"[가-힣]")
METHODS = ("get", "post", "put", "patch", "delete")


def _key_routes(app) -> set[tuple[str, str]]:
    """Returns the routes that depend on current_principal directly: the ones a key can call.

    Dependencies such as current_user answer a key with 404.
    """
    from .routes.deps import current_principal

    out = set()
    for path, r in api_routes(app.routes):
        if any(d.call is current_principal for d in r.dependant.dependencies):
            out |= {(m, path) for m in r.methods}
    return out


def api_routes(routes, prefix: str = ""):
    """Yields each APIRoute with its full path.

    An included router is a wrapper object in recent FastAPI versions, so this descends through
    its original_router.
    """
    from fastapi.routing import APIRoute

    for r in routes:
        if isinstance(r, APIRoute):
            yield prefix + r.path, r
        elif (inner := getattr(r, "original_router", None)) is not None:
            yield from api_routes(inner.routes, prefix + (getattr(r.include_context, "prefix", "") or ""))


def _refs(node: Any, found: set[str]) -> None:
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "$ref" and isinstance(v, str):
                found.add(v.rsplit("/", 1)[-1])
            else:
                _refs(v, found)
    elif isinstance(node, list):
        for v in node:
            _refs(v, found)


def _drop_console_fields(schema: dict) -> None:
    props = schema.get("properties") or {}
    gone = [k for k, v in props.items() if v.get(CONSOLE_FIELD)]
    for k in gone:
        del props[k]
    if gone and "required" in schema:
        schema["required"] = [k for k in schema["required"] if k not in gone]


def build(app, full: dict) -> dict:
    """Builds the public copy from the full OpenAPI schema. Raises ValueError on a broken rule."""
    full = copy.deepcopy(full)
    names = {t["name"] for t in TAGS}
    problems = []

    paths: dict[str, dict] = {}
    tagged: set[tuple[str, str]] = set()
    for path, item in full["paths"].items():
        for method, op in item.items():
            if method not in METHODS or not names & set(op.get("tags", [])):
                continue
            tagged.add((method.upper(), path))
            if not op.get("summary") or not op.get("description"):
                problems.append(f"{method.upper()} {path} needs an English summary and description")
            if missing := [status for status in ALWAYS if str(status) not in op["responses"]]:
                problems.append(f"{method.upper()} {path} doesn't list {missing} — give it responses=errors(…)")
            op["parameters"] = [x for x in op.get("parameters", []) if not x.get("schema", {}).get(CONSOLE_FIELD)]
            if not op["parameters"]:
                del op["parameters"]
            # It becomes a URL on the site, so keep it readable. FastAPI's default is a long
            # name with the path appended
            op["operationId"] = re.sub(r"_v1_.*$", "", op["operationId"]).replace("_", "-")
            paths.setdefault(path, {})[method] = op

    expected = _key_routes(app) - PEOPLE_ONLY
    for method, path in sorted(expected - tagged):
        problems.append(f"{method} {path} takes keys but has no public tag — tag it, or add it to PEOPLE_ONLY")
    for method, path in sorted(tagged - expected):
        problems.append(f"{method} {path} has a public tag but doesn't take keys")

    # Only the schemas the selected routes reach, following references all the way down
    keep: set[str] = set()
    _refs(paths, keep)
    components = full["components"]["schemas"]
    while True:
        more: set[str] = set()
        for name in keep:
            _refs(components[name], more)
        if more <= keep:
            break
        keep |= more
    # The name FastAPI gives a form body (Body_upload_document_v1_documents_post) reads badly,
    # so rename it
    renamed = {n: _body_name(n) for n in keep if n.startswith("Body_")}
    schemas = {}
    for name in sorted(keep):
        s = components[name]
        _drop_console_fields(s)
        # A model-level description is the class docstring, written for readers of the code.
        # The public copy keeps only the field descriptions
        s.pop("description", None)
        schemas[renamed.get(name, name)] = s

    public = {
        "openapi": full["openapi"],
        "info": {"title": "Sergo HTTP API", "version": full["info"]["version"], "description": INTRO},
        "servers": [{"url": "https://sergo.example.com", "description": "Your Sergo install"}],
        "security": [{"key": []}],
        "tags": TAGS,
        "paths": {p: paths[p] for p in sorted(paths, key=lambda p: _order(p, paths[p]))},
        "components": {
            "schemas": schemas,
            "securitySchemes": {"key": {
                "type": "http", "scheme": "bearer",
                "description": "An agent key (`sgk_s_…`) or a personal key (`sgk_u_…`, `sgk_uw_…`)",
            }},
        },
    }
    for old, new in renamed.items():
        public = _rename_ref(public, old, new)
        public["components"]["schemas"][new]["title"] = new
    for where in _korean(public)[:5]:
        problems.append(f"Korean text at {where} — give it an English description, or mark it with CONSOLE_FIELD")
    if problems:
        raise ValueError("public-api.json can't be built:\n  " + "\n  ".join(problems))
    return public


def _body_name(name: str) -> str:
    """Body_upload_document_v1_documents_post → UploadDocumentForm"""
    op = re.sub(r"_v1_.*$", "", name.removeprefix("Body_"))
    return "".join(w.capitalize() for w in op.split("_")) + "Form"


def _rename_ref(node: Any, old: str, new: str) -> Any:
    if isinstance(node, dict):
        return {k: (f"#/components/schemas/{new}" if k == "$ref" and v == f"#/components/schemas/{old}"
                    else _rename_ref(v, old, new)) for k, v in node.items()}
    if isinstance(node, list):
        return [_rename_ref(v, old, new) for v in node]
    return node


def _korean(node: Any, at: str = "") -> list[str]:
    if isinstance(node, dict):
        return [w for k, v in node.items() for w in _korean(v, f"{at}/{k}")]
    if isinstance(node, list):
        return [w for i, v in enumerate(node) for w in _korean(v, f"{at}/{i}")]
    return [at] if isinstance(node, str) and HANGUL.search(node) else []


def _order(path: str, item: dict) -> int:
    """Returns the position of a path: that of its earliest operation.

    The site's OpenAPI plugin lists the operations of a group in path order.
    """
    return min(ORDER.index(k) if (k := f"{m.upper()} {path}") in ORDER else len(ORDER) for m in item)
