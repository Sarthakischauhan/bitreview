#!/bin/sh
set -eu
cd "$(dirname "$0")"
exec uv run --locked --all-extras garmrr dev "$@"
