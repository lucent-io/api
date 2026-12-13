FROM ghcr.io/astral-sh/uv:0.11.29 AS uv

FROM python:3.12-slim
WORKDIR /app

COPY --from=uv /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project --no-cache

RUN useradd --uid 10001 --create-home faber && \
    install -d -o faber -g faber -m 0750 /data /data/files

COPY app ./app
COPY core ./core
COPY alembic ./alembic
COPY alembic.ini run.sh ./
COPY scripts/create_user.py ./scripts/create_user.py

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH=/app \
    PYTHONUNBUFFERED=1 \
    ENV=production \
    APP_CONFIG_FILEPATH=/data/config.yaml

USER faber
EXPOSE 8000
CMD ["bash", "/app/run.sh"]
