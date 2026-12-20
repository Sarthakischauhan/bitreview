#!/bin/sh
# Single-machine mode: agent on localhost, webhook receiver on $PORT, both as UID 10001.
set -e
mkdir -p "$(dirname "$STATE_DB")" "$SNAPSHOT_ROOT"
chown -R 10001 "$(dirname "$STATE_DB")" "$SNAPSHOT_ROOT"
run() { setpriv --reuid=10001 --regid=10001 --clear-groups "$@"; }
run uvicorn bitreview.agent.service:app --host 127.0.0.1 --port 8000 --no-access-log &
exec setpriv --reuid=10001 --regid=10001 --clear-groups \
  uvicorn bitreview.github.webhook:app --host 0.0.0.0 --port "${PORT:-8080}" --no-access-log
