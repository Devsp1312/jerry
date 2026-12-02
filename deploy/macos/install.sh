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

# Overridable so tests can run this script against a fake launchctl without touching the real one.
LAUNCHCTL="${JERRY_LAUNCHCTL:-launchctl}"
PAUSE="${JERRY_INSTALL_PAUSE:-1}"
GONE_TRIES="${JERRY_INSTALL_GONE_TRIES:-20}"
BOOTSTRAP_TRIES="${JERRY_INSTALL_BOOTSTRAP_TRIES:-5}"
HEALTH_TRIES="${JERRY_INSTALL_HEALTH_TRIES:-30}"

fail() {
  echo "ERROR: $*" >&2
  exit 1
}

job_loaded() {
  "$LAUNCHCTL" print "$DOMAIN/$LABEL" >/dev/null 2>&1
}

# bootout returns before launchd has removed the job; bootstrapping in that window fails with
# "Bootstrap failed: 5: Input/output error" and leaves nothing loaded.
unload_job() {
  "$LAUNCHCTL" bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  local i
  for ((i = 0; i < GONE_TRIES; i++)); do
    job_loaded || return 0
    sleep "$PAUSE"
  done
  fail "$LABEL is still loaded after $GONE_TRIES checks; run: launchctl bootout $DOMAIN/$LABEL"
}

load_job() {
  local i out
  for ((i = 1; i <= BOOTSTRAP_TRIES; i++)); do
    if out="$("$LAUNCHCTL" bootstrap "$DOMAIN" "$PLIST" 2>&1)"; then
      return 0
    fi
    echo "bootstrap attempt $i/$BOOTSTRAP_TRIES failed: ${out:-no output}" >&2
    unload_job
    sleep "$PAUSE"
  done
  fail "could not load $LABEL after $BOOTSTRAP_TRIES attempts (last error: ${out:-none})"
}

wait_for_health() {
  local port url i
  port="$(set -a; . "$ENV_FILE" >/dev/null 2>&1; echo "${JERRY_PORT:-8787}")"
  url="http://127.0.0.1:$port/healthz"
  for ((i = 0; i < HEALTH_TRIES; i++)); do
    if curl -fsS --max-time 3 "$url" >/dev/null 2>&1; then
      echo "Healthy: $url"
      return 0
    fi
    sleep "$PAUSE"
  done
  echo "--- last lines of $LOG_DIR/jerry.log ---" >&2
  { tail -n 15 "$LOG_DIR/jerry.log" || true; } >&2
  fail "Jerry did not answer $url within $HEALTH_TRIES checks; the agent is installed but not serving"
}

if [[ "${1:-}" == "uninstall" ]]; then
  unload_job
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
if command -v plutil >/dev/null 2>&1; then plutil -lint "$PLIST" >/dev/null; fi

unload_job
load_job
"$LAUNCHCTL" kickstart -k "$DOMAIN/$LABEL" || fail "launchctl kickstart failed for $LABEL"
wait_for_health

echo "Installed $PLIST"
echo "Logs: $LOG_DIR/jerry.log"
echo "Token: grep JERRY_API_TOKEN \"$ENV_FILE\""
