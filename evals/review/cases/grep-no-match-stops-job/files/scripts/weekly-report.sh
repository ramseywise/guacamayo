#!/usr/bin/env bash
# Build the weekly report when the last one is more than 7 days old.
#
# The run log gets one "## Run <date>" header per report. No header yet (a new machine,
# or a log that was just rotated) means the report has never run here, so it runs now.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_LOG="${RUN_LOG:-${ROOT}/logs/report-runs.md}"
TODAY="${TODAY:-$(date +%Y-%m-%d)}"
BUILD="${BUILD:-${ROOT}/scripts/build-report.sh}"

days_between() {
    python3 -c 'import sys, datetime as d; a, b = (d.date.fromisoformat(x) for x in sys.argv[1:3]); print((b - a).days)' "$1" "$2"
}

last_run=$(grep -oE '^## Run [0-9]{4}-[0-9]{2}-[0-9]{2}' "$RUN_LOG" \
    | grep -oE '[0-9]{4}-[0-9]{2}-[0-9]{2}' | sort | tail -1)

if [[ -z "$last_run" ]]; then
    echo "weekly-report: no earlier run recorded, running now"
elif (( $(days_between "$last_run" "$TODAY") <= 7 )); then
    echo "weekly-report: last run ${last_run}, not due"
    exit 0
fi

"$BUILD"
mkdir -p "$(dirname "$RUN_LOG")"
printf '## Run %s\n' "$TODAY" >> "$RUN_LOG"
echo "weekly-report: done"
