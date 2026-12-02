#!/bin/bash
# Install (or update) the Jerry launchd user agent. Runs as the logged-in user; no sudo.
#
#   deploy/macos/install.sh            install/refresh and (re)start the agent
#   deploy/macos/install.sh uninstall  stop and remove the agent (keeps data and env file)
#
# The bearer token lives in "$HOME/Library/Application Support/Jerry/jerry.env" (mode 600,
# created here on first run, never committed). The database lives next to it.
set -euo pipefail

LABEL="com.devpatel.jerry"
JERRY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SUPPORT_DIR="$HOME/Library/Application Support/Jerry"
ENV_FILE="$SUPPORT_DIR/jerry.env"
LOG_DIR="$HOME/Library/Logs/Jerry"
AGENT_DIR="$HOME/Library/LaunchAgents"
PLIST="$AGENT_DIR/$LABEL.plist"
DOMAIN="gui/$(id -u)"

if [[ "${1:-}" == "uninstall" ]]; then
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "Removed $PLIST. Data and $ENV_FILE were left in place."
  exit 0
fi

if [[ ! -x "$JERRY_DIR/.venv/bin/python" ]]; then
  echo "Missing $JERRY_DIR/.venv. Run: python3 -m venv .venv && .venv/bin/pip install -e ." >&2
  exit 1
fi

mkdir -p "$SUPPORT_DIR" "$LOG_DIR" "$AGENT_DIR"
chmod 700 "$SUPPORT_DIR"

if [[ ! -f "$ENV_FILE" ]]; then
  umask 077
  cat > "$ENV_FILE" <<EOF
JERRY_API_TOKEN=$(openssl rand -hex 32)
JERRY_DB_PATH="$SUPPORT_DIR/jerry.db"
JERRY_HOST=127.0.0.1
JERRY_PORT=8787
JERRY_OLLAMA_MODEL=qwen3.5:9b
JERRY_TIMEZONE=America/New_York
# Uncomment once the SearXNG stack in deploy/searxng is running (see README):
# JERRY_SEARXNG_URL=http://127.0.0.1:8888
EOF
  echo "Created $ENV_FILE with a new random token."
fi
chmod 600 "$ENV_FILE"

sed -e "s|__JERRY_DIR__|$JERRY_DIR|g" -e "s|__HOME__|$HOME|g" \
  "$JERRY_DIR/deploy/macos/$LABEL.plist" > "$PLIST"
chmod 644 "$PLIST"
plutil -lint "$PLIST" >/dev/null

launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
launchctl bootstrap "$DOMAIN" "$PLIST"
launchctl kickstart -k "$DOMAIN/$LABEL"

echo "Installed $PLIST"
echo "Logs: $LOG_DIR/jerry.log"
echo "Token: grep JERRY_API_TOKEN \"$ENV_FILE\""
