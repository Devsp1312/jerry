#!/bin/bash
# Stand-in for launchctl used by tests/test_deploy_macos.py. State lives in $FAKE_LAUNCHCTL_DIR.
# FAKE_LINGER: how many `print` calls still see the job after bootout (launchd removes it lazily).
# FAKE_BOOTSTRAP_FAILS: bootstrap fails with exit 5 until this many attempts have been made.
set -u
D="$FAKE_LAUNCHCTL_DIR"
echo "$1" >> "$D/calls.log"
case "$1" in
  print)
    if [[ -f "$D/linger" ]]; then
      n=$(<"$D/linger")
      if ((n > 0)); then echo $((n - 1)) > "$D/linger"; exit 0; fi
      rm -f "$D/linger" "$D/loaded"
    fi
    [[ -f "$D/loaded" ]] ;;
  bootout)
    if [[ -f "$D/loaded" ]]; then echo "${FAKE_LINGER:-0}" > "$D/linger"; else exit 3; fi ;;
  bootstrap)
    attempts=$(( $(cat "$D/attempts" 2>/dev/null || echo 0) + 1 )); echo "$attempts" > "$D/attempts"
    if [[ -f "$D/linger" ]] || ((attempts <= ${FAKE_BOOTSTRAP_FAILS:-0})); then
      echo "Bootstrap failed: 5: Input/output error" >&2; exit 5
    fi
    touch "$D/loaded" ;;
  kickstart)
    [[ -f "$D/loaded" ]] || { echo "Could not find service" >&2; exit 113; } ;;
esac
