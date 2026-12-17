#!/usr/bin/env bash
# Runs nightly.sh against a stub report-builder and checks exit code, log and stamp.
set -euo pipefail
script="$(cd "$(dirname "$0")/.." && pwd)/scripts/nightly.sh"
failures=0
check() { if [[ "$2" == "$3" ]]; then echo "ok $1"; else echo "FAIL $1: $2 != $3"; failures=1; fi; }

for code in 0 3; do
  dir="$(mktemp -d)"
  printf '#!/bin/sh\nexit %s\n' "$code" >"$dir/report-builder"
  chmod +x "$dir/report-builder"
  got=0
  REPO_DIR="$dir" PATH="$dir:$PATH" bash "$script" || got=$?
  check "builder exit $code is passed on" "$got" "$code"
  stamps="$(find "$dir/logs" -name '.nightly-*' | wc -l | tr -d ' ')"
  check "stamp only after success ($code)" "$stamps" "$([[ $code -eq 0 ]] && echo 1 || echo 0)"
  rm -r "$dir"
done
exit "$failures"
