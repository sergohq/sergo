# slim-trixie pins Debian 13 (current stable). A bare "slim" tag silently jumps to the next Debian
# release.
FROM python:3.13-slim-trixie

COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /uvx /bin/

# The build context is the repository root, because packages/ are path dependencies. The only
# lock file is this image's own.
WORKDIR /app/apps/processor-baseline
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy

# Dependencies get their own layer, so a code-only change reinstalls nothing. Path packages need
# their source to install, so they are skipped here (--no-install-package) and installed below
# together with the source.
COPY apps/processor-baseline/pyproject.toml apps/processor-baseline/uv.lock ./
COPY packages/search/pyproject.toml /app/packages/search/
COPY packages/processor/pyproject.toml /app/packages/processor/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project \
      --no-install-package sergo-processor --no-install-package sergo-search

COPY packages/search /app/packages/search
COPY packages/processor /app/packages/processor
COPY apps/processor-baseline ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

ENV PATH="/app/apps/processor-baseline/.venv/bin:$PATH"

# Bake the page splitter's tokenizer (o200k) into the image. Without it the first job tries to
# download it from the internet.
ENV TIKTOKEN_CACHE_DIR=/app/tiktoken
RUN python -c "import tiktoken; tiktoken.get_encoding('o200k_base')"

CMD ["python", "-m", "processor_baseline.main", "serve"]
