#!/usr/bin/env bash
# session-wake-nudge.sh — SessionStart hook (GUA-150 step 2).
# Emits the wake nudge as a JSON context block, extended from static text to a
# live status: loop state (last insights / feedback / retro, undecided retro
# proposals), board staleness, growth count.
#
# Must never fail the session start: every read degrades to "?" and the JSON
# always emits — a broken status line is still a nudge.

set -uo pipefail

# WAKE_NUDGE_REPO_DIR may override for testing (normally absent).
REPO_DIR="${WAKE_NUDGE_REPO_DIR:-$(cd "$(dirname "$0")/../.." && pwd)}"
TELEMETRY_DIR="${REPO_DIR}/.sounding/telemetry"
LOOP_STATUS="${TELEMETRY_DIR}/loop-status.json"
BOARD="${TELEMETRY_DIR}/board.json"
GROWTH_FILE="${REPO_DIR}/.sounding/growth/growth.md"

# --- loop state ---
# Read from loop-status.json, which `telemetry --loop-status` writes on every board
# tick. The hook derives nothing itself: one writer, so the nudge, /meta-wake and the
# dashboard cannot disagree. (The cascade counters this line used to print had no
# writer after 2026-09-01.)
loop_line="status file missing (uv run telemetry --loop-status)"
if [ -f "${LOOP_STATUS}" ] && command -v jq >/dev/null 2>&1; then
    parsed="$(jq -r '
        (.stages // {}) as $s
        | [ $s | to_entries[] | select(.value.overdue == true) | .key ] as $late
        | "insights \($s.insights.last // "never"), feedback \($s.feedback.last // "never"), "
          + "retro \($s.retro.last_applied // "never") \($s.retro.last_applied_date // "")"
          + ", undecided retro proposals: \(.proposals.undecided // "?")"
          + (if ($late | length) > 0 then " | OVERDUE: \($late | join(", "))" else "" end)
          + " (as of \((.collected_at // "?")[0:16]))"
    ' "${LOOP_STATUS}" 2>/dev/null || true)"
    loop_line="${parsed:-status file unreadable}"
fi

# --- board staleness ---
board_status="missing"
if [ -f "${BOARD}" ] && command -v jq >/dev/null 2>&1; then
    collected_at="$(jq -r '(.collected_at // empty)' "${BOARD}" 2>/dev/null || true)"
    if [ -n "${collected_at:-}" ]; then
        # macOS date: -j -f parses; strip fractional seconds if present
        clean_ts="$(echo "${collected_at}" | sed -E 's/\.[0-9]+//; s/Z$//; s/\+00:00$//')"
        collected_ts="$(date -ju -f '%Y-%m-%dT%H:%M:%S' "${clean_ts}" '+%s' 2>/dev/null || echo 0)"
        if [ "${collected_ts}" -gt 0 ] 2>/dev/null; then
            age_min=$(( ($(date '+%s') - collected_ts) / 60 ))
            if [ "${age_min}" -gt 30 ]; then
                board_status="STALE (${age_min}m old — board ticks every 10m)"
            else
                board_status="fresh (${age_min}m old)"
            fi
        else
            board_status="unparseable collected_at"
        fi
    fi
fi

# --- growth count ---
growth_count=0
if [ -f "${GROWTH_FILE}" ]; then
    growth_count="$(grep -cE '^[0-9]{4}-[0-9]{2}-[0-9]{2}' "${GROWTH_FILE}" 2>/dev/null || true)"
    growth_count="${growth_count:-0}"
fi

content="Identity workspace (Sounding): run /meta-wake before starting work.
loop: ${loop_line}
board: ${board_status}
growth: ${growth_count} entries"

if command -v jq >/dev/null 2>&1; then
    jq -n --arg c "${content}" \
        '{hookSpecificOutput: {hookEventName: "SessionStart", additionalContext: $c}}'
else
    # jq missing — fall back to the static nudge (no dynamic parts to escape)
    printf '{"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "Identity workspace (Sounding): run /meta-wake before starting work."}}'
fi
exit 0
