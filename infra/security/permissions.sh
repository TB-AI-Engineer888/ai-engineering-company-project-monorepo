#!/bin/sh
# Run once on the application host, then do day-to-day work as healthcore-ops.
# Code, logs, and secrets are separate directories.
set -eu
ROOT="${1:-/opt/healthcore}"
install -d -o healthcore-ops -g healthcore-ops -m 750 "$ROOT/code"
install -d -o healthcore-ops -g healthcore-ops -m 750 "$ROOT/logs"
install -d -o healthcore-ops -g healthcore-ops -m 700 "$ROOT/secrets"
