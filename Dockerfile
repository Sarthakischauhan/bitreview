FROM python:3.12-slim AS base
WORKDIR /app
RUN pip install --no-cache-dir httpx==0.28.1 && mkdir /snapshots && chown 10001 /snapshots
FROM base AS agent
RUN apt-get update && apt-get install -y --no-install-recommends ripgrep && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir symphony-harness==0.0.17 symphony-core==0.0.13 fastapi==0.141.1 uvicorn==0.52.1
COPY agent.py cassette.py repo_tools.py reviewer.py ./
USER 10001
CMD ["uvicorn","agent:app","--host","0.0.0.0","--no-access-log"]
FROM base AS worker
RUN pip install --no-cache-dir 'PyJWT[crypto]==2.13.0' fastapi==0.141.1 uvicorn==0.52.1 && mkdir /state && chown 10001 /state
COPY chat.py learning.py policy.py snapshot.py webhook.py worker.py ./
USER 10001
EXPOSE 8080
CMD ["uvicorn","webhook:app","--host","0.0.0.0","--port","8080","--no-access-log"]
