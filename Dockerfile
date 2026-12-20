FROM python:3.12-slim AS base
WORKDIR /app
ENV PYTHONPATH=/app/src
RUN pip install --no-cache-dir httpx==0.28.1 && mkdir /snapshots && chown 10001 /snapshots
FROM base AS agent
RUN apt-get update && apt-get install -y --no-install-recommends ripgrep && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir symphony-harness==0.0.17 symphony-core==0.0.13 fastapi==0.141.1 uvicorn==0.52.1
COPY src/garmrr/__init__.py src/garmrr/contract.py src/garmrr/
COPY src/garmrr/agent src/garmrr/agent
COPY src/garmrr/tools src/garmrr/tools
USER 10001
CMD ["uvicorn","garmrr.agent.service:app","--host","0.0.0.0","--no-access-log"]
FROM base AS worker
RUN pip install --no-cache-dir 'PyJWT[crypto]==2.13.0' fastapi==0.141.1 uvicorn==0.52.1 && mkdir /state && chown 10001 /state
COPY src/garmrr/__init__.py src/garmrr/contract.py src/garmrr/config.py src/garmrr/
COPY src/garmrr/github src/garmrr/github
USER 10001
EXPOSE 8080
CMD ["uvicorn","garmrr.github.webhook:app","--host","0.0.0.0","--port","8080","--no-access-log"]
FROM base AS all
RUN apt-get update && apt-get install -y --no-install-recommends ripgrep && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir symphony-harness==0.0.17 symphony-core==0.0.13 fastapi==0.141.1 uvicorn==0.52.1 'PyJWT[crypto]==2.13.0'
COPY src/garmrr src/garmrr
COPY deploy/start.sh /app/start.sh
ENV AGENT_URL=http://127.0.0.1:8000 STATE_DB=/data/reviews.sqlite3 SNAPSHOT_ROOT=/data/snapshots PORT=8080
EXPOSE 8080
CMD ["/app/start.sh"]
