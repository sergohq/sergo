# Sergo

A self-hosted document backend for AI agents. Sergo reads your PDFs, Office files and scans. Your
agents search them over MCP, look at the original pages when text alone isn't enough, and each one
reads only the folders you pick.

Sergo is in pre-release, licensed under the [Business Source License 1.1](LICENSE.md) (BUSL-1.1).
You can copy, modify, fork and redistribute the source under its terms. Personal non-commercial
use, non-commercial use by non-profit organizations (excluding government and public bodies), and
non-production use (including development, testing and evaluation) are free, with no evaluation
time limit. Other production use, including running it in production at a company or public body
or offering it as a hosted service, requires a commercial license.
Each version becomes available under Apache License 2.0 four years after its first public release
under BUSL-1.1. See [LICENSE.md](LICENSE.md) for the full terms.

The two libraries Sergo is built on, [`packages/search`](packages/search/) (sergo-search) and
[`packages/processor`](packages/processor/) (sergo-processor), are under the Apache License 2.0 instead:
you can use them in any project, commercial or not. Each has its `LICENSE` file.

## Run it

You need Docker with Compose, and a few GB of memory for Docker.

```bash
docker compose up -d --build
```

When the containers are healthy, open the console at `http://localhost:3000`. The first time, it
asks you to choose a password for the `admin` account; type it twice and you're signed in. That
screen stays open for 15 minutes after the api starts. If you miss it, run
`docker compose restart api` and open the page again.

The documentation, from getting started to configuration and the MCP and HTTP API references, is at
https://sergohq.com/docs/. It follows the latest release, so a detail may differ from the source you
have.

## What's inside

| Folder | What it is |
|---|---|
| `apps/api` | The API server (FastAPI): accounts, folders and sharing, processing approvals, credits, search, agent keys and MCP |
| `apps/console` | The web console (React and Vite) |
| `apps/processor-baseline` | Processors that read PDF, Word, PowerPoint and text files, and read pages with a model for Standard (AI) |
| `apps/processor-libreoffice` | The processor that turns office files into PDF with LibreOffice |
| `packages/processor` | `sergo-processor`: the job queue and the contract processors are built on |
| `packages/search` | `sergo-search`: index definitions, kept in Postgres or OpenSearch, and search over them |
| `contracts` | The HTTP and MCP contracts, written from the code |
| `compose.yaml` | The whole stack. `compose.override.example.yaml` adds development tools, such as a fake model provider |

The services share one Postgres database. Processors take jobs from a queue in that database rather
than over HTTP, so you can run more of them without changing the API.

Each package and image has a README beside its code, and the two packages have a `docs/` folder
with the contract, settings and internals. Start with `packages/processor/README.md` and
`packages/search/README.md`.

## Develop

- Python uses [uv](https://docs.astral.sh/uv/). `uv sync` at the top sets up the API and both
  packages. Each processor image has its own lock: run `uv run pytest` in its folder.
- Tests run with `uv run pytest apps/api/tests`, `uv run pytest packages/search` and
  `uv run pytest packages/processor`. The API and processor tests need a Postgres database they
  can wipe, named `*test*` and given as `SERGO_TEST_DATABASE_URL`.
- The scenario scripts in `apps/api/scripts` test a running stack end to end and clean up after
  themselves. Start the stack with the `fake-llm` service from `compose.override.example.yaml`, then,
  for example, `uv run --package sergo-api python -I apps/api/scripts/processing_scenarios.py`.
- The console: `npm ci` and `npm run dev` in `apps/console`. `npm run types` rewrites its API types
  from `contracts/openapi.json`.

## Contact

For a commercial license, a partnership, or anything else, write to contact@sergohq.com. Bug reports
and questions are welcome as GitHub issues. We aren't taking pull requests yet.

Third-party material and dependencies are listed in [NOTICE.md](NOTICE.md).
