#!/bin/bash
# Volumes mount as root, so fix their owner and then drop privileges.
set -eu
for path in "$(dirname "$STATE_DB")" "$SNAPSHOT_ROOT" ${SESSION_DIR:-}; do
  mkdir -p "$path"
  chown 10001 "$path"
done
exec setpriv --reuid=10001 --regid=10001 --clear-groups garmrr serve
