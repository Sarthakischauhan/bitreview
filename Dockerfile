FROM python:3.12-slim AS base
WORKDIR /app
ENV PATH=/app/.venv/bin:$PATH UV_PYTHON_DOWNLOADS=never HOST=0.0.0.0
RUN pip install --no-cache-dir uv==0.13.15 && mkdir /snapshots /state /sessions && chown 10001 /snapshots /state /sessions
COPY pyproject.toml uv.lock README.md ./
COPY src ./src

FROM base AS worker
RUN uv sync --locked --no-editable --no-dev --extra worker
USER 10001
EXPOSE 8080
CMD ["garmrr","serve"]

FROM base AS runtime
RUN apt-get update && apt-get install -y --no-install-recommends ripgrep util-linux && rm -rf /var/lib/apt/lists/*
RUN uv sync --locked --no-editable --no-dev --extra agent --extra symphony --extra sandbox --extra tracing

FROM runtime AS agent
USER 10001
EXPOSE 8000
CMD ["garmrr","agent"]

FROM runtime AS all
RUN uv sync --locked --no-editable --no-dev --all-extras
COPY deploy/start.sh /app/start.sh
ENV AGENT_URL=http://127.0.0.1:8000 STATE_DB=/data/reviews.sqlite3 SNAPSHOT_ROOT=/data/snapshots PORT=8080
EXPOSE 8080
CMD ["/app/start.sh"]
