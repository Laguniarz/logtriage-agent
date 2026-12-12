# syntax=docker/dockerfile:1

# --- stage 1: build the environment with uv (build tools stay out of the final image) ---
FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /app

# Dependencies first: this layer is cached and not rebuilt when only the code changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Then the project itself, installed as a regular (non-editable) package.
COPY README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

# --- stage 2: small runtime image ---
FROM python:3.12-slim
RUN useradd --create-home --uid 1000 app
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY --chown=app:app data/samples ./data/samples
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1
USER app

# Klucz API NIE jest wbudowany w obraz. Podaj go przy uruchomieniu:
#   docker run --rm --env-file .env logtriage classify data/samples/tickets.csv --limit 2
ENTRYPOINT ["logtriage"]
CMD ["--help"]
