#!/usr/bin/env bash
# Nightly report job, started by launchd. Failures show up in nightly.log.
set -uo pipefail

REPO_DIR="${REPO_DIR:-$HOME/reports}"
LOG_FILE="$REPO_DIR/logs/nightly.log"
STAMP_FILE="$REPO_DIR/logs/.nightly-$(date +%F)"

cd "$REPO_DIR" || exit 1
mkdir -p logs || exit 1

if [[ -f "$STAMP_FILE" ]]; then
  echo "$(date '+%F %T') already ran today" >>"$LOG_FILE"
  exit 0
fi

report-builder --all >>"$LOG_FILE" 2>&1
STATUS=$?
FINISHED_AT="$(date '+%F %T')"

if [[ $STATUS -eq 0 ]]; then
  touch "$STAMP_FILE"
  echo "$FINISHED_AT report built" >>"$LOG_FILE"
else
  echo "$FINISHED_AT report FAILED (exit $STATUS)" >>"$LOG_FILE"
fi
exit "$STATUS"
