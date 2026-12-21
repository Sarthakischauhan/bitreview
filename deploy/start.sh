#!/bin/bash
set -eu
mkdir -p "$(dirname "$STATE_DB")" "$SNAPSHOT_ROOT"
chown 10001 "$(dirname "$STATE_DB")" "$SNAPSHOT_ROOT"
run=(setpriv --reuid=10001 --regid=10001 --clear-groups)
if [[ "${GARMRR_IN_PROCESS:-false}" == true ]]; then
  exec "${run[@]}" garmrr serve
fi
(
  unset APP_PRIVATE_KEY APP_PRIVATE_KEY_PATH APP_ID WEBHOOK_SECRET INSTALLATION_ID
  export HOST=127.0.0.1 PORT=8000
  exec "${run[@]}" garmrr agent
) &
agent=$!
(
  unset AI_GATEWAY_API_KEY VERCEL_AI_GATEWAY_API_KEY GOOGLE_API_KEY
  unset GARMRR_RUN_TOKEN OPENAI_API_KEY ANTHROPIC_API_KEY GEMINI_API_KEY OPENROUTER_API_KEY XAI_API_KEY SPRITES_TOKEN E2B_API_KEY LANGFUSE_SECRET_KEY
  exec "${run[@]}" garmrr serve
) &
worker=$!
trap 'kill "$agent" "$worker" 2>/dev/null || true; wait || true' EXIT
trap 'exit 0' INT TERM
wait -n
exit 1
