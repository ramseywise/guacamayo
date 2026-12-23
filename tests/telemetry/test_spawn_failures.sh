#!/usr/bin/env bash
# tests/telemetry/test_spawn_failures.sh — how the headless spawns report failure.
#
# From 2026-11-20 to 2026-12-17 every spawn died with "claude: command not found" while
# actions.jsonl said "declined, claude exited 0", once per 10-minute tick. These cases
# pin the failure path. They drive the retro spawn; insights shares spawn_skill.
#
# Run: bash tests/telemetry/test_spawn_failures.sh
set -uo pipefail

SCRIPT="$(cd "$(dirname "$0")/../.." && pwd)/scripts/telemetry-cron.sh"
TODAY="$(date '+%Y-%m-%d')"
PASS=0
FAIL=0

check() {  # check LABEL EXPECTED ACTUAL
    if [ "$2" = "$3" ]; then
        echo "PASS: $1"; PASS=$((PASS + 1))
    else
        echo "FAIL: $1 (expected '$2', got '$3')"; FAIL=$((FAIL + 1))
    fi
}

setup() {
    TMP="$(mktemp -d)"
    REPO="${TMP}/repo"
    ACTIONS="${REPO}/.sounding/telemetry/actions.jsonl"
    STAMP="${REPO}/.sounding/telemetry/stamps/retro-spawn-${TODAY}"
    OUTPUT="${REPO}/.sounding/insights/${TODAY}-retro-auto.md"
    CALLS="${TMP}/calls"
    mkdir -p "${REPO}/.sounding/telemetry" "${TMP}/bin" "${TMP}/home"
    printf '{"retro_due":2,"retro_acked":1}\n' > "${REPO}/.sounding/telemetry/cascade-state.json"
    printf '#!/bin/sh\nexit 0\n' > "${TMP}/bin/uv"
    chmod +x "${TMP}/bin/uv"
    ln -s "$(command -v jq)" "${TMP}/bin/jq"
}

# stub_claude PATH BODY — a fake CLI that counts its calls, then runs BODY
stub_claude() {
    mkdir -p "$(dirname "$1")"
    # shellcheck disable=SC2016  # $0 belongs to the generated script, not this one
    printf '#!/bin/sh\necho "$0" >> "%s"\n%s\n' "${CALLS}" "$2" > "$1"
    chmod +x "$1"
}

# The launchd environment: minimal PATH, and a HOME with no real CLI to fall back to.
# Extra arguments are VAR=value pairs.
tick() {
    env -i HOME="${TMP}/home" PATH="${TMP}/bin:/usr/bin:/bin" \
        TELEMETRY_CRON_REPO_DIR="${REPO}" "$@" bash "${SCRIPT}" board 2>/dev/null
}

calls() { [ -f "${CALLS}" ] && wc -l < "${CALLS}" | tr -d ' ' || echo 0; }
last() { tail -1 "${ACTIONS}" 2>/dev/null | jq -r ".$1"; }
exists() { [ -e "$1" ] && echo yes || echo no; }

setup
tick; code=$?
check "missing CLI: tick exits 127" 127 "${code}"
check "missing CLI: outcome is failed" failed "$(last outcome)"
check "missing CLI: reason names the cause" "claude CLI not found" "$(last reason)"
check "missing CLI: no success stamp" no "$(exists "${STAMP}")"
tick
check "missing CLI: second tick adds no row" 1 "$(wc -l < "${ACTIONS}" | tr -d ' ')"
rm -rf "${TMP}"

setup
stub_claude "${TMP}/bin/claude" "exit 3"
tick; code=$?
check "nonzero exit: tick passes the code on" 3 "${code}"
check "nonzero exit: real code recorded" "claude exited 3" "$(last reason)"
check "nonzero exit: outcome is failed" failed "$(last outcome)"
tick
check "nonzero exit: not retried the same day" 1 "$(calls)"
rm "${STAMP}.failed"
stub_claude "${TMP}/bin/claude" "echo proposals > '${OUTPUT}'"
tick
check "deleting the .failed stamp allows a retry" acted "$(last outcome)"
check "the retry writes the success stamp" yes "$(exists "${STAMP}")"
rm -rf "${TMP}"

setup
stub_claude "${TMP}/bin/claude" "exit 0"
tick
check "exit 0 without output is a failure" "claude exited 0 but wrote no output" "$(last reason)"
check "exit 0 without output: no success stamp" no "$(exists "${STAMP}")"
rm -rf "${TMP}"

setup
stub_claude "${TMP}/bin/claude" "exec sleep 30"
tick TELEMETRY_SPAWN_TIMEOUT_SECS=1
check "a hung CLI is killed and reported" "claude timed out after 1s" "$(last reason)"
check "a hung CLI does not leave the lock" no "$(exists "${REPO}/.sounding/telemetry/retro-spawn.lock")"
rm -rf "${TMP}"

setup
ext="${TMP}/home/.vscode/extensions/anthropic.claude-code"
stub_claude "${ext}-2.1.99-x/resources/native-binary/claude" "echo old > '${OUTPUT}'"
stub_claude "${ext}-2.1.351-x/resources/native-binary/claude" "echo new > '${OUTPUT}'"
tick
check "falls back to the newest VS Code CLI" new "$(cat "${OUTPUT}" 2>/dev/null)"
rm -rf "${TMP}"

setup
stub_claude "${TMP}/bin/claude" "echo \"\${ANTHROPIC_API_KEY:-unset}\" > '${OUTPUT}'"
echo 'ANTHROPIC_API_KEY=from-dotenv' > "${REPO}/.env"
tick
check "the spawn does not inherit the API key" unset "$(cat "${OUTPUT}" 2>/dev/null)"
rm "${STAMP}"
tick
check "unreviewed proposals block a new retro" proposals_pending "$(last reason)"
check "unreviewed proposals: CLI not called again" 1 "$(calls)"
rm -rf "${TMP}"

# A counter that is not a number used to be pasted into the row unquoted, leaving a line
# no reader could parse. Every row must be JSON whatever the inputs were.
setup
printf '{"retro_due":"x\\"y","retro_acked":1}\n' > "${REPO}/.sounding/telemetry/cascade-state.json"
stub_claude "${TMP}/bin/claude" "echo proposals > '${OUTPUT}'"
tick
check "bad evidence: a row is still written" 1 "$(wc -l < "${ACTIONS}" 2>/dev/null | tr -d ' ')"
check "bad evidence: the row is valid JSON" acted "$(last outcome)"
check "bad evidence: kept as text, not dropped" string "$(last 'evidence | type')"
rm -rf "${TMP}"

# The weekly sweep used to write its once-a-day stamp before running, so a failed sweep
# could not be rerun that day.
sweep() { env -i HOME="${TMP}/home" PATH="${TMP}/bin:/usr/bin:/bin" \
    TELEMETRY_CRON_REPO_DIR="${REPO}" bash "${SCRIPT}" sweep 2>/dev/null; }
SWEEP_STAMP_REL=".sounding/telemetry/stamps/sweep-${TODAY}"

setup
printf '#!/bin/sh\nexit 1\n' > "${TMP}/bin/uv"
sweep; code=$?
check "failed sweep: exit code passed on" 1 "${code}"
check "failed sweep: no stamp" no "$(exists "${REPO}/${SWEEP_STAMP_REL}")"
check "failed sweep: lock released" no "$(exists "${REPO}/.sounding/telemetry/sweep.lock")"
printf '#!/bin/sh\necho ran >> "%s"\nexit 0\n' "${CALLS}" > "${TMP}/bin/uv"
sweep
check "failed sweep: can be rerun the same day" 1 "$(calls)"
check "good sweep: stamp written" yes "$(exists "${REPO}/${SWEEP_STAMP_REL}")"
sweep
check "good sweep: not run twice in a day" 1 "$(calls)"
rm -rf "${TMP}"

echo ""
echo "Results: ${PASS} passed, ${FAIL} failed"
[ "${FAIL}" -eq 0 ]
