# slim-trixie pins Debian 13. A bare `slim` tag moves to the next Debian release without notice.
FROM python:3.13-slim-trixie

COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /uvx /bin/

# The build context is the repository root: a uv workspace has one lock file at the root and one
# venv at /app/.venv. --package installs only this process's workspace member.
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy

# Dependencies get their own layer, so a code-only change does not reinstall them. --frozen reads
# the member list, so every member's pyproject must be present. Their sources are not needed yet
# (--no-install-workspace).
COPY pyproject.toml uv.lock ./
COPY apps/api/pyproject.toml apps/api/
COPY packages/search/pyproject.toml packages/search/
COPY packages/processor/pyproject.toml packages/processor/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --package sergo-api --no-install-workspace --no-dev

COPY packages/search packages/search
COPY packages/processor packages/processor
COPY apps/api/sergo apps/api/sergo
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --package sergo-api --no-dev

ENV PATH="/app/.venv/bin:$PATH"
WORKDIR /app/apps/api

EXPOSE 8000

# Startup runs the migrations, the bootstrap and then the server, with no manual setup.
CMD ["python", "-m", "sergo.serve"]
