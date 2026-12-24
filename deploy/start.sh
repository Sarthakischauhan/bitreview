#!/bin/bash
# Volumes mount as root, so fix their owner and then drop privileges.
set -eu
for path in "$(dirname "$STATE_DB")" "$SNAPSHOT_ROOT" ${SESSION_DIR:-}; do
  mkdir -p "$path"
  chown 10001 "$path"
done
# The key file may be readable only by its owner, so read it before dropping privileges.
if [ -z "${APP_PRIVATE_KEY:-}" ] && [ -f "${APP_PRIVATE_KEY_PATH:-}" ]; then
  APP_PRIVATE_KEY=$(cat "$APP_PRIVATE_KEY_PATH")
  export APP_PRIVATE_KEY
fi
# Symphony looks for its settings in HOME, and this user cannot read /root.
HOME=$(dirname "$STATE_DB")
export HOME
exec setpriv --reuid=10001 --regid=10001 --clear-groups garmrr serve
