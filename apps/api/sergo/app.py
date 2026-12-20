"""The API surface. The code is the source of truth, and contracts/openapi.json is a copy
generated from it (contract_check).

Routes live under routes/, one module per resource. A missing path and a resource the caller may
not see both answer 404, so the two cannot be told apart.
"""

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text

from sergo_processor import sealed

from . import housekeeping, schemas
from .core import VERSION, config
from .core.db import async_engine, dispose, search_runtime
from .core.errors import ApiError
from .documents import uploads
from .mcp_surface import McpApp
from .processing import approvals, credits
from .routes import (
    admin,
    agent_keys,
    auth,
    batch,
    documents,
    email_codes,
    feedback,
    folders,
    me,
    notices,
    oauth,
    people,
    personal_keys,
    processing,
    search,
    signup,
    trash,
)
from .routes import credits as credit_routes
from .search import indexes, opensearch

# What the api repeats on a timer inside its own process, so there is no separate worker image:
# the work, the seconds between two runs, and what the log calls it when it fails.
TIMERS = (
    (housekeeping.sweep, housekeeping.EVERY_SECONDS, "housekeeping"),
    (indexes.sync_waiting, config.SYNC_EVERY_SECONDS, "sync"),
    # settles the jobs that have ended
    (credits.settle_due, credits.EVERY_SECONDS, "settling"),
    # decides the requests that were waiting for measurement
    (approvals.decide_pending, approvals.EVERY_SECONDS, "deciding waiting approvals"),
)


async def _repeat(work, seconds: float, what: str) -> None:
    """Runs `work` over and over. A failure is logged and the next run goes ahead."""
    log = logging.getLogger(work.__module__)  # under the name of the module that owns the work
    while True:
        try:
            await work()
        except Exception:
            log.exception("%s failed", what)
        await asyncio.sleep(seconds)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # The master key that seals provider keys. Created on first start, on the volume shared with
    # the processors that call models
    sealed.ensure_key()
    # The OpenSearch address is an install setting. Apply it before search and sync use it
    await opensearch.apply(search_runtime())
    tasks = [asyncio.create_task(_repeat(*timer)) for timer in TIMERS]
    yield
    for t in tasks:
        t.cancel()
    await dispose()


log = logging.getLogger(__name__)
app = FastAPI(title="Sergo API", version=VERSION, lifespan=lifespan)
app.add_middleware(uploads.EarlySizeCheck)


@app.exception_handler(ApiError)
def api_error_handler(_request: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"code": exc.code, "message": exc.message},
                        headers=exc.headers)


# How many errors a 422 message carries, so a long list that is wrong throughout does not make
# an endless line. The log has all of them
SHOWN_ERRORS = 5


def _reasons(exc: RequestValidationError) -> list[tuple[str, str, str]]:
    """Returns (where, type, why) for each validation error.

    Keys are read with get and values cast to str: if this handler raised, the 422 would become
    a 500.
    """
    out = []
    for err in exc.errors():
        loc = [str(part) for part in err.get("loc") or ()]
        why = str(err.get("msg") or "invalid")
        if err.get("type") == "json_invalid" and len(loc) == 2:
            # The second item of loc is the position of the bad character, not a field name.
            # Why it is bad is only in ctx
            ctx = err.get("ctx")
            why = f"{why} at character {loc.pop()}"
            if isinstance(ctx, dict) and ctx.get("error"):
                why = f"{why} ({ctx['error']})"
        where = ".".join(loc) or "request"
        out.append((where, str(err.get("type") or ""), why))
    return out


@app.exception_handler(RequestValidationError)
def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Same error shape as ApiError. The submitted value (input) goes into neither the response
    # nor the log: it could be a password
    reasons = _reasons(exc)
    log.info("invalid request %s %s: %s", request.method, request.url.path,
             "; ".join(f"{where} [{kind}] {why}" for where, kind, why in reasons))
    message = "; ".join(f"{where}: {why}" for where, _, why in reasons[:SHOWN_ERRORS])
    if len(reasons) > SHOWN_ERRORS:
        message += f" (+{len(reasons) - SHOWN_ERRORS} more)"
    return JSONResponse(status_code=422, content={"code": "invalid_request", "message": message})


def openapi() -> dict:
    """Builds the OpenAPI schema with the errors this app really sends.

    Every /v1 operation gets a `default` response of the one error shape (Error). The 422 that
    FastAPI adds on its own describes a validation error this app never sends, so it is dropped
    unless the route declared a 422 itself.
    """
    if app.openapi_schema is None:
        schema = FastAPI.openapi(app)
        components = schema["components"]["schemas"]
        components.pop("HTTPValidationError", None)
        components.pop("ValidationError", None)
        components["Error"] = schemas.Error.model_json_schema(
            mode="serialization", ref_template="#/components/schemas/{model}"
        )
        error = {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}}}
        for path, item in schema["paths"].items():
            if not path.startswith("/v1/"):
                continue
            for operation in item.values():
                responses = operation["responses"]
                if responses.get("422", {}).get("description") == "Validation Error":
                    del responses["422"]
                responses["default"] = {"description": "An error — `code` names it", **error}
        app.openapi_schema = schema
    return app.openapi_schema


app.openapi = openapi


@app.get("/healthz")
async def healthz() -> dict:
    # The compose healthcheck: healthy only when the DB answers too
    async with async_engine().connect() as conn:
        await conn.execute(text("SELECT 1"))
    return {"status": "ok"}


app.include_router(auth.router)
app.include_router(signup.router)
app.include_router(email_codes.router)
app.include_router(me.router)
app.include_router(oauth.router)
app.include_router(folders.router)
app.include_router(documents.router)
app.include_router(trash.router)
app.include_router(batch.router)
app.include_router(processing.router)
app.include_router(search.router)
app.include_router(agent_keys.router)
app.include_router(personal_keys.router)
app.include_router(people.router)
app.include_router(feedback.router)
app.include_router(notices.router)
app.include_router(credit_routes.router)
app.include_router(admin.router)


# MCP is outside the REST contract, so it is left out of the OpenAPI schema. The protocol version
# is negotiated when a client connects
app.add_route("/mcp", McpApp(), methods=["GET", "POST", "DELETE"], include_in_schema=False)


# A catch-all, not part of the contract, so it is left out of the OpenAPI schema
@app.api_route(
    "/v1/{rest:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    include_in_schema=False,
)
async def not_yet(rest: str) -> None:
    raise ApiError(404, "not_found", "No such route, or it isn't implemented yet")
