# slim-trixie pins Debian 13 (current stable). A bare "slim" tag silently jumps to the next Debian
# release.
FROM python:3.13-slim-trixie

COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /uvx /bin/

# LibreOffice comes from the -nogui packages: every filter is there, and without the X dependencies
# the download is hundreds of MB smaller.
# Fonts: CJK fonts, so Korean documents do not render without glyphs, and substitutes with the same
# character widths as the Office default fonts (Arial, Times and Courier → Liberation, Calibri →
# Carlito, Cambria → Caladea). Without those, text is drawn in the wider DejaVu, so titles overflow
# and axis labels are cut off. Fonts whose widths do not match are not added: more of them gain
# nothing and only make the substitution less predictable.
# DejaVu is listed explicitly because unknown font names fall to it. fontconfig requires DejaVu "or"
# Liberation, so installing Liberation alone leaves DejaVu out, and unknown names would go to the
# monospace Liberation Mono.
# HOME is where soffice writes its cache.
RUN apt-get update && apt-get install -y --no-install-recommends \
      libreoffice-writer-nogui libreoffice-calc-nogui libreoffice-impress-nogui \
      fonts-noto-cjk fonts-dejavu-core \
      fonts-liberation fonts-crosextra-carlito fonts-crosextra-caladea \
    && rm -rf /var/lib/apt/lists/*
# Maps Calibri Light and CJK names such as Malgun Gothic, Batang and MS PGothic to installed fonts.
# Names fontconfig does not know fall to DejaVu.
COPY apps/processor-libreoffice/fonts/35-sergo-office-aliases.conf /etc/fonts/conf.d/
RUN fc-cache -f
# Keeps documents from calling out or running macros. This is a system-layer setting, so the per-job
# profiles cannot override it (see README.md).
COPY apps/processor-libreoffice/config/sergo-lockdown.xcd /usr/lib/libreoffice/share/registry/
ENV HOME=/tmp

# The build context is the repository root, because packages/ are path dependencies. The only lock
# file is this image's own.
WORKDIR /app/apps/processor-libreoffice
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy

# Dependencies get their own layer, so a code-only change reinstalls nothing. Path packages need
# their source to install, so they are skipped here (--no-install-package) and installed below
# together with the source.
COPY apps/processor-libreoffice/pyproject.toml apps/processor-libreoffice/uv.lock ./
COPY packages/search/pyproject.toml /app/packages/search/
COPY packages/processor/pyproject.toml /app/packages/processor/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project \
      --no-install-package sergo-processor --no-install-package sergo-search

COPY packages/search /app/packages/search
COPY packages/processor /app/packages/processor
COPY apps/processor-libreoffice ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

ENV PATH="/app/apps/processor-libreoffice/.venv/bin:$PATH"

CMD ["python", "-m", "processor_libreoffice.main", "serve"]
