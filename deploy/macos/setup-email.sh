#!/bin/bash
# Set up Jerry's email ingestion on this Mac. Runs as the logged-in user; no sudo.
#
#   deploy/macos/setup-email.sh              ask for the mailbox, save it, test it, start the worker
#   deploy/macos/setup-email.sh --install-only   (re)install and start the worker job, no credentials
#   deploy/macos/setup-email.sh --check      test the saved mailbox login and exit
#   deploy/macos/setup-email.sh --remove     stop the worker and delete the saved mailbox settings
#
# Credentials go into "$HOME/Library/Application Support/Jerry/jerry.env" (mode 600), the same
# file the API reads. The password is read without echo and never printed, logged or put on a
# command line. Only the email worker job is touched; the API job keeps running.
set -euo pipefail

LABEL="com.devpatel.jerry.email"
JERRY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SUPPORT_DIR="${JERRY_SUPPORT_DIR:-$HOME/Library/Application Support/Jerry}"
ENV_FILE="${JERRY_ENV_FILE:-$SUPPORT_DIR/jerry.env}"
LOG_DIR="$HOME/Library/Logs/Jerry"
AGENT_DIR="$HOME/Library/LaunchAgents"
PLIST="$AGENT_DIR/$LABEL.plist"
DOMAIN="gui/$(id -u)"
PYTHON="${JERRY_PYTHON:-$JERRY_DIR/.venv/bin/python}"
MODE="${1:-setup}"

die() { echo "setup-email: $*" >&2; exit 1; }

[[ -x "$PYTHON" ]] || die "missing $PYTHON (run: python3 -m venv .venv && .venv/bin/pip install -e .)"
[[ -f "$ENV_FILE" ]] || die "missing $ENV_FILE (run deploy/macos/install.sh first)"

load_env() { set -a; source "$ENV_FILE"; set +a; }

run_check() {
  ( load_env; cd "$JERRY_DIR"; "$PYTHON" -m jerry.email_worker --check )
}

install_job() {
  mkdir -p "$LOG_DIR" "$AGENT_DIR"
  sed -e "s|__JERRY_DIR__|$JERRY_DIR|g" -e "s|__HOME__|$HOME|g" \
    "$JERRY_DIR/deploy/macos/$LABEL.plist" > "$PLIST"
  chmod 644 "$PLIST"
  plutil -lint "$PLIST" >/dev/null
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  # bootout is asynchronous: wait until the job is really gone before loading it again.
  for _ in $(seq 1 20); do
    launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1 || break
    sleep 0.5
  done
  launchctl bootstrap "$DOMAIN" "$PLIST"
  launchctl kickstart -k "$DOMAIN/$LABEL"
  echo "Email worker started ($LABEL). Log: $LOG_DIR/email-worker.log"
}

# Rewrite the env file without any JERRY_IMAP_ lines, then append the new ones (mode 600).
write_settings() {
  local tmp
  tmp="$(mktemp "$ENV_FILE.XXXXXX")"
  chmod 600 "$tmp"
  grep -v -E '^(export )?JERRY_IMAP_(HOST|PORT|USER|PASSWORD|FOLDER)=' "$ENV_FILE" > "$tmp" || true
  if [[ "$MODE" != "--remove" ]]; then
    {
      printf 'JERRY_IMAP_HOST="%s"\n' "$1"
      printf 'JERRY_IMAP_USER="%s"\n' "$2"
      printf 'JERRY_IMAP_PASSWORD="%s"\n' "$3"
      printf 'JERRY_IMAP_FOLDER="%s"\n' "$4"
    } >> "$tmp"
  fi
  mv "$tmp" "$ENV_FILE"
  chmod 600 "$ENV_FILE"
}

case "$MODE" in
  --install-only) install_job; exit 0 ;;
  --check) run_check; exit $? ;;
  --remove)
    write_settings "" "" "" ""
    launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
    rm -f "$PLIST"
    echo "Email worker stopped and mailbox settings removed from $ENV_FILE."
    exit 0 ;;
  setup) ;;
  *) die "unknown option $MODE" ;;
esac

echo "Jerry reads one mailbox folder, read-only. Use a dedicated address that you forward receipts to."
echo "Gmail: imap.gmail.com + an app password (needs 2-Step Verification). iCloud: imap.mail.me.com."
echo "Outlook.com: outlook.office365.com."
echo

HOST="${JERRY_SETUP_HOST:-}"; USER_ADDR="${JERRY_SETUP_USER:-}"; FOLDER="${JERRY_SETUP_FOLDER:-}"
[[ -n "$HOST" ]] || read -r -p "IMAP host [imap.gmail.com]: " HOST
HOST="${HOST:-imap.gmail.com}"
[[ -n "$USER_ADDR" ]] || read -r -p "Mailbox address (the one you forward to): " USER_ADDR
[[ -n "$USER_ADDR" ]] || die "a mailbox address is required"
[[ -n "$FOLDER" ]] || read -r -p "Folder to read [INBOX]: " FOLDER
FOLDER="${FOLDER:-INBOX}"
PASSWORD="${JERRY_SETUP_PASSWORD:-}"
if [[ -z "$PASSWORD" ]]; then
  read -r -s -p "App password (typing is hidden): " PASSWORD; echo
fi
[[ -n "$PASSWORD" ]] || die "an app password is required"
[[ "$HOST" == *gmail* ]] && PASSWORD="${PASSWORD// /}"
case "$HOST$USER_ADDR$FOLDER$PASSWORD" in
  *$'\n'*|*\"*|*\'*|*\\*|*\$*|*\`*) die "quotes, backslashes, \$, backticks and newlines are not supported in these values" ;;
esac

BACKUP="$ENV_FILE.bak"
cp -p "$ENV_FILE" "$BACKUP"; chmod 600 "$BACKUP"
write_settings "$HOST" "$USER_ADDR" "$PASSWORD" "$FOLDER"
unset PASSWORD

echo "Testing the login..."
if ! run_check; then
  mv "$BACKUP" "$ENV_FILE"; chmod 600 "$ENV_FILE"
  die "the mailbox test failed, so nothing was saved. Fix the details and run this again."
fi
rm -f "$BACKUP"
echo "Saved to $ENV_FILE (mode 600)."
install_job
echo "Watch it in the Jerry Mac app (Email), or: curl -H \"Authorization: Bearer \$TOKEN\" 127.0.0.1:8787/v1/email/status"
