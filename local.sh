#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ ! -x edge/node_modules/.bin/workerd ]; then
    npm install --prefix edge --no-save --no-package-lock workerd@1.20261216.1
fi
exec uv run --python 3.12 --no-project --with '.[worker,agent]' --with python-dotenv python edge/local.py "$@"
