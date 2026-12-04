#!/bin/bash
# Launched by launchd (com.devpatel.jerry.email). Loads the same env file as the API, then
# polls the forwarding mailbox. Without mailbox credentials the worker idles and reports
# "not_configured" instead of failing.
set -euo pipefail

JERRY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ENV_FILE="${JERRY_ENV_FILE:-$HOME/Library/Application Support/Jerry/jerry.env}"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "jerry-email: env file not found: $ENV_FILE (run deploy/macos/install.sh)" >&2
  exit 78
fi
if [[ "$(stat -f '%Lp' "$ENV_FILE")" != "600" ]]; then
  echo "jerry-email: $ENV_FILE must have mode 600" >&2
  exit 78
fi

set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

cd "$JERRY_DIR"
exec "$JERRY_DIR/.venv/bin/python" -m jerry.email_worker "$@"
