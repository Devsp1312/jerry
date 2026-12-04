#!/bin/bash
# Stand-in for launchctl in tests/test_deploy_email.py. State lives in $FAKE_LAUNCHCTL_DIR.
set -u
D="$FAKE_LAUNCHCTL_DIR"
echo "$*" >> "$D/calls.log"
case "$1" in
  print) [[ -f "$D/loaded" ]] ;;
  bootout) rm -f "$D/loaded" ;;
  bootstrap) touch "$D/loaded" ;;
  kickstart) [[ -f "$D/loaded" ]] || exit 113 ;;
esac
