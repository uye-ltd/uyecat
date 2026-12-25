# Build the virtual environment, then copy it into a slim runtime. Build context: server/.
FROM ghcr.io/astral-sh/uv:0.12.24@sha256:3af4716e991d6956a41e573eab705d0ee08500cd829ed30293eb8472f372c65a AS uv

FROM python:3.14-slim@sha256:03d49e06b761277805c529646a538515c22d7b1e2240fc62b704b0e027a2ae2e AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Resolve dependencies first so application edits do not invalidate the layer.
COPY pyproject.toml uv.lock ./
COPY packages/uyecat/pyproject.toml packages/uyecat/
RUN uv sync --locked --no-dev --no-install-workspace --no-editable
COPY src ./src
COPY packages/uyecat/src ./packages/uyecat/src
RUN uv sync --locked --no-dev --no-editable

# Hot reload for compose.dev.yaml, which mounts the sources read-only; an editable install reads them.
FROM build AS development
RUN uv sync --locked --no-dev \
    && useradd --system --uid 10001 --user-group --no-create-home uyecat
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UYECAT_LOG_DIR=/tmp/logs
COPY alembic.ini ./
COPY migrations ./migrations
USER uyecat
ENTRYPOINT ["uyecat"]

FROM python:3.14-slim@sha256:03d49e06b761277805c529646a538515c22d7b1e2240fc62b704b0e027a2ae2e
# Apply Debian security fixes that the pinned base image does not include yet.
# pip is unused at runtime; its bundled SBOM lists vendored libraries that scanners flag.
RUN apt-get update \
    && apt-get upgrade --yes --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall --yes --root-user-action=ignore pip \
    && useradd --system --uid 10001 --user-group --no-create-home uyecat
COPY --from=build /app/.venv /app/.venv
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UYECAT_LOG_DIR=/tmp/logs
WORKDIR /app
# `db` commands look for these next to the nearest pyproject.toml.
COPY pyproject.toml alembic.ini ./
COPY migrations ./migrations
USER uyecat

ENTRYPOINT ["uyecat"]
CMD ["--help"]
