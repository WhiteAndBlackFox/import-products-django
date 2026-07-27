# syntax=docker/dockerfile:1

# ---- base: общий системный слой, без зависимостей проекта и без entrypoint --
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock ./

# ---- prod: только runtime-зависимости, свой entrypoint --------------------
FROM base AS prod

RUN uv sync --frozen --no-dev --no-install-project
COPY . .
RUN uv sync --frozen --no-dev

COPY docker/entrypoint.prod.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
ENTRYPOINT ["/entrypoint.sh"]

# ---- dev: + dev-зависимости (pytest, ruff), свой entrypoint ----------------
FROM base AS dev

RUN uv sync --frozen --no-install-project
COPY . .
RUN uv sync --frozen

COPY docker/entrypoint.dev.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
ENTRYPOINT ["/entrypoint.sh"]
