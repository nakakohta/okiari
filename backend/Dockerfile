FROM ghcr.io/astral-sh/uv:0.13.13 AS uv
FROM python:3.13.18-slim-trixie AS build

WORKDIR /app
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_LINK_MODE=copy UV_HTTP_TIMEOUT=45
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project

FROM python:3.13.18-slim-trixie
RUN groupadd --gid 10001 okiari && useradd --uid 10001 --gid 10001 --no-create-home okiari
WORKDIR /app
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY --from=build /opt/venv /opt/venv
COPY app ./app
COPY migrations ./migrations
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--ws-max-size", "16384", "--ws-max-queue", "4", "--timeout-graceful-shutdown", "10"]
