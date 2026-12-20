# AGENTS.md

Notes for coding agents working in this source tree. What Sergo is, how to run it and what each
folder holds are in [README.md](README.md); read that first.

## Layout

- `apps/api` is the API server and the only place that runs database migrations. `packages/search`
  and `packages/processor` are libraries it depends on, in one uv workspace with it.
- Inside `apps/api/sergo`, `routes/` holds the HTTP handlers, one module per resource. A handler
  takes the request, opens the transaction and shapes the response. What it does is in the
  packages beside it: `core` (configuration, the database and its tables, storage, mail), `access`
  (sessions, keys, accounts, who sees which folder), `search`, `processing` and `documents`. The
  MCP surface (`mcp_surface.py`) calls the same functions, so keep code that does not need the
  request out of `routes/`. `schemas/` holds the response models.
- The modules left at the top of `sergo` are the app, its two surfaces and the commands an
  installation is run with (`python -m sergo.serve`, `sergo.users`, `sergo.doctor`,
  `sergo.housekeeping`, `sergo.contract_check`). Their names appear in the documentation, so
  don't move them.
- In `apps/console/src`, `api/` is the client and the types of what the API returns, `lib/` and
  `hooks/` are helpers with no screen of their own, `components/` are pieces several screens use,
  and `screens/` has a file or a folder per screen. `mocks/` is the mock API behind
  `npm run dev:mock`: when a route or a response changes, change its handler there too.
- `apps/processor-baseline` and `apps/processor-libreoffice` are separate projects, each with its
  own `pyproject.toml` and `uv.lock`. They are not workspace members, so run `uv` inside their
  folder.
- The services share one Postgres database. Processors take jobs from a queue in that database
  (`packages/processor`), not over HTTP.
- Each package and processor image has a README beside its code, and the two packages have a
  `docs/` folder with the contract, settings and internals. Read the one for the part you are
  changing, and update it in the same change when what it says stops being true.
- Sergo has one version. `apps/api`, the two packages, the two processor images and the console
  carry the same number, and the API and the MCP server report the one in `apps/api/pyproject.toml`
  (`sergo.core.VERSION`). `apps/api/tests/test_version.py` checks that they agree. The `version`
  of each processor class is something else: it says how a file was read and decides when a
  document needs processing again, so it changes only with the reading itself.

## Checks

- Package tests: `uv run pytest packages/search` and `uv run pytest packages/processor`. The
  processor tests skip unless `SERGO_TEST_DATABASE_URL` points at a Postgres database they may wipe.
- Processor images: `uv run pytest` inside `apps/processor-baseline` or
  `apps/processor-libreoffice`.
- API tests: `uv run pytest apps/api/tests`. Pure functions need nothing. The rest call the app in
  the same process against `SERGO_TEST_DATABASE_URL` (a database named `*test*`; every table is
  dropped) and skip without it. Add a test there when you change a rule with edges, or behavior
  that depends on time or on requests arriving together.
- The API's end-to-end tests are the scenario scripts in `apps/api/scripts`, which run against a
  live stack and clean up after themselves. Start the stack with the `fake-llm` service from
  `compose.override.example.yaml`, then run one, for example
  `uv run --package sergo-api python -I apps/api/scripts/processing_scenarios.py`.
- Console: `npm run typecheck` and `npm run build` in `apps/console`.
- Lint: ruff is set up in the top `pyproject.toml`. The tree is not lint-clean yet, so check the
  files you touch (`uv run ruff check <path>`) rather than the whole tree.

## Contracts

- The files in `contracts/` are written from the code. Don't edit them by hand.
- After changing a route, a schema or an MCP tool, run
  `uv run --package sergo-api python -m sergo.contract_check write` and review the diff. Then run
  `npm run types` in `apps/console` to rewrite its API types.

## REST API

- An error is `ApiError(status, code, message)`, with the status and the code written as
  literals. Callers branch on the code, so a code goes out with one status only.
  `contracts/errors.json` lists every code under its status, and the contract check fails when a
  code has two.
- 404 covers both missing and not allowed. 409 is a clash with the current state: the name
  already exists, the thing is in use, or the work is under way. 422 is a request that breaks a
  rule. 403 is a refusal about something the caller already knows exists.
- A route a key can call lists the error statuses to expect with `responses=errors(…)`
  (`public_api.py`). Every operation already has a `default` response of the `Error` shape.
- A PATCH body subclasses `schemas.Patch` and changes only the fields sent. Type a field
  `T | None` when null empties it, and `T = schemas.NOT_SENT` when it cannot be empty: null then
  answers 422.
- Name the body of a create `New<Resource>` and the body of a PATCH `<Resource>Patch`.

## Database

- Access is SQLAlchemy Core. There is no ORM.
- Migrations are Alembic, in `apps/api/sergo/migrations`. They cover the tables of all three Python
  parts (`sergo`, `sergo_search`, `sergo_processor`), and the API applies them when it starts. A
  table change needs a migration in the same change.
- A table name's prefix says who owns it: `processors` and `processor_*` belong to
  `packages/processor`, `processing_*` is the API's processing configuration, and the other API
  tables and the search package's tables have no prefix.

## Python

- Write everything async, since FastAPI may call it.
- CLIs use Typer. Only the processor images' entry point (`main.py`) uses argparse, to keep the
  image's dependencies small.
- Log output is in English.
- Keep lines within 100 columns, docstrings included.

## Comments and documents

- Comments, docstrings, READMEs and the packages' `docs/` are in English. Korean appears only as
  data, such as example words for the Korean analyzer, font names and test samples. Leave that as
  it is.
- Keep comments short, and say why rather than what. Don't describe the change itself ("added
  this").
- Use the names the code uses (claim, lease, heartbeat, release and so on) rather than new words
  for them.

## License

- Sergo is under the Business Source License 1.1; the terms and their parameters are in
  [LICENSE.md](LICENSE.md). Copying, changing and redistributing are allowed, and so is
  non-production use. Production use is free only as far as the Additional Use Grant there allows;
  any other production use, a hosted service for others included, needs a commercial license.
- `packages/search` and `packages/processor` are under the Apache License 2.0 instead (the `LICENSE`
  file in each, and `license` in their `pyproject.toml`). Code moved into them from the rest of the
  tree changes license with it, so move code there only on purpose.
- Every copy, changed or not, keeps LICENSE.md as it is. Don't edit its terms or parameters.
