#!/usr/bin/env bash
# tests/telemetry/test_spawn_failures.sh — how the headless spawns report failure.
#
# From 2026-11-20 to 2026-12-17 every spawn died with "claude: command not found" while
# actions.jsonl said "declined, claude exited 0", once per 10-minute tick. These cases
# pin the failure path. They drive the retro spawn; insights shares spawn_skill.
#
# Run: bash tests/telemetry/test_spawn_failures.sh
set -uo pipefail

SCRIPT="$(cd "$(dirname "$0")/../.." && pwd)/src/tools/jobs/telemetry-cron.sh"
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
    # No retro report at all: the retro is due.
    mkdir -p "${REPO}/.sounding/telemetry" "${REPO}/.sounding/insights" "${TMP}/bin" "${TMP}/home"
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
        TELEMETRY_CRON_REPO_DIR="${REPO}" "$@" bash "${SCRIPT}" retro 2>/dev/null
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
check "a report under 7 days old blocks a new retro: CLI not called again" 1 "$(calls)"
check "a report under 7 days old: no new row" 1 "$(wc -l < "${ACTIONS}" | tr -d ' ')"
rm -rf "${TMP}"

# A run started by hand from inside a Claude Code session carries CLAUDECODE; the child
# must not see it, nor the API key, whichever way they arrived.
setup
stub_claude "${TMP}/bin/claude" "env > '${TMP}/child-env'; echo proposals > '${OUTPUT}'"
tick CLAUDECODE=1 ANTHROPIC_API_KEY=from-shell
child_has() { grep -q "^$1=" "${TMP}/child-env" 2>/dev/null && echo yes || echo no; }
check "the spawn ran" yes "$(exists "${TMP}/child-env")"
check "the spawn does not inherit CLAUDECODE" no "$(child_has CLAUDECODE)"
check "the spawn does not inherit an exported API key" no "$(child_has ANTHROPIC_API_KEY)"
rm -rf "${TMP}"

# Evidence used to be pasted into the row unquoted, so one odd value left a line no
# reader could parse. Every row must be JSON whatever the inputs were.
setup
old="${REPO}/.sounding/insights/2026-01-01-retro-\"R1.md"
echo report > "${old}"
touch -t 202601010000 "${old}"
stub_claude "${TMP}/bin/claude" "echo proposals > '${OUTPUT}'"
tick
check "odd report name: a row is still written" 1 "$(wc -l < "${ACTIONS}" 2>/dev/null | tr -d ' ')"
check "odd report name: the row is valid JSON" acted "$(last outcome)"
check "odd report name: evidence names the report" '2026-01-01-retro-"R1.md' "$(last evidence.newest_report)"
rm -rf "${TMP}"

# Every unattended spawn carries its bounds (#190): a turn cap, a spend cap, and no
# tool that commits, pushes, opens a PR or reaches the network, and no tool or MCP
# server beyond the list the loop skills use.
setup
stub_claude "${TMP}/bin/claude" "printf '%s\\n' \"\$@\" > '${TMP}/argv'; echo proposals > '${OUTPUT}'"
tick
argv_has() { grep -qxF -- "$1" "${TMP}/argv" 2>/dev/null && echo yes || echo no; }
for flag in --max-turns --max-budget-usd --tools "Read,Grep,Glob,Edit,Write,Bash,Skill" \
    --strict-mcp-config --disallowedTools \
    "Bash(git commit:*)" "Bash(git push:*)" "Bash(git -C * commit*)" "Bash(git -C * push*)" \
    "Bash(gh pr create:*)" "Bash(gh pr merge:*)" "Bash(curl:*)" WebFetch; do
    check "spawn argv carries ${flag}" yes "$(argv_has "${flag}")"
done
rm -rf "${TMP}"

# A spawn may write its own output and nothing git tracks or would track (#190). The
# output is under .sounding/, git-ignored, so a clean spawn leaves `git status` as it was.
git_repo() {
    printf '.sounding/\nlogs/\ndata/\n' > "${REPO}/.gitignore"
    mkdir -p "${REPO}/docs"
    echo readme > "${REPO}/README.md"
    echo board > "${REPO}/docs/dashboard.html"
    git -C "${REPO}" init -q
    git -C "${REPO}" add -A
    git -C "${REPO}" -c user.name=t -c user.email=t@example.com commit -qm init
}
setup
git_repo
stub_claude "${TMP}/bin/claude" "echo proposals > '${OUTPUT}'"
tick; code=$?
check "clean spawn in a git checkout: acted" acted "$(last outcome)"
check "clean spawn in a git checkout: exit 0" 0 "${code}"
rm -rf "${TMP}"

setup
git_repo
stub_claude "${TMP}/bin/claude" "echo proposals > '${OUTPUT}'; echo edited >> '${REPO}/README.md'"
tick; code=$?
check "spawn edits a tracked file: outcome is failed" failed "$(last outcome)"
check "spawn edits a tracked file: reason names the file" yes \
    "$(last reason | grep -q 'working tree changed during the spawn: .*README.md' && echo yes || echo no)"
check "spawn edits a tracked file: tick fails" 1 "${code}"
check "spawn edits a tracked file: no success stamp" no "$(exists "${STAMP}")"
rm -rf "${TMP}"

setup
git_repo
stub_claude "${TMP}/bin/claude" "echo proposals > '${OUTPUT}'; echo new > '${REPO}/scripts-new.sh'"
tick
check "spawn adds an untracked file: outcome is failed" failed "$(last outcome)"
rm -rf "${TMP}"

setup
git_repo
echo dirty >> "${REPO}/README.md"
stub_claude "${TMP}/bin/claude" "echo proposals > '${OUTPUT}'; echo more >> '${REPO}/README.md'"
tick
check "spawn edits an already-modified file: outcome is failed" failed "$(last outcome)"
rm -rf "${TMP}"

setup
git_repo
stub_claude "${TMP}/bin/claude" "echo proposals > '${OUTPUT}'; cd '${REPO}' && \
git -c user.name=t -c user.email=t@example.com commit -qm sneaky --allow-empty"
tick
check "spawn commits: outcome is failed" failed "$(last outcome)"
rm -rf "${TMP}"

setup
git_repo
echo dirty >> "${REPO}/README.md"
stub_claude "${TMP}/bin/claude" "echo proposals > '${OUTPUT}'; mkdir -p '${REPO}/data'; echo refreshed > '${REPO}/data/dashboard.html'"
tick
check "a dirty tree before the spawn, and a refreshed local page, are not failures" acted "$(last outcome)"
rm -rf "${TMP}"

setup
git_repo
stub_claude "${TMP}/bin/claude" "echo proposals > '${OUTPUT}'; echo real > '${REPO}/docs/dashboard.html'"
tick
check "spawn rewrites the tracked sample page: outcome is failed" failed "$(last outcome)"
rm -rf "${TMP}"

# No `claude -p` call in the script may bypass run_skill, where the bounds live.
# shellcheck disable=SC2016  # ${bin} is the script's text, matched literally
check "one claude -p call site, inside run_skill" 1 \
    "$(grep -c -- '"${bin}" -p ' "${SCRIPT}")"
check "no bare claude -p call" 0 "$(grep -v '^ *#' "${SCRIPT}" | grep -cE '(^|[^{"])claude -p ')"

# Sweep lock: a held lock is a recorded decline, a stale one is reclaimed.
sweep_tick() {
    env -i HOME="${TMP}/home" PATH="${TMP}/bin:/usr/bin:/bin" \
        TELEMETRY_CRON_REPO_DIR="${REPO}" "$@" bash "${SCRIPT}" sweep 2>/dev/null
}
sweeps() { grep -c -- '--sweep' "${TMP}/uv-calls" 2>/dev/null || true; }
setup
printf '#!/bin/sh\necho "$*" >> "%s"\nexit 0\n' "${TMP}/uv-calls" > "${TMP}/bin/uv"
ln -s "$(command -v perl)" "${TMP}/bin/perl" 2>/dev/null
: > "${TMP}/uv-calls"
mkdir "${REPO}/.sounding/telemetry/sweep.lock"
sweep_tick
check "held sweep lock: sweep not run" 0 "$(sweeps)"
check "held sweep lock: a declined row is written" "sweep declined lockfile_held" \
    "$(jq -r 'select(.action=="sweep") | [.action, .outcome, .reason] | join(" ")' "${ACTIONS}" 2>/dev/null)"
sweep_tick
check "held sweep lock: one row a day" 1 "$(grep -c '"action":"sweep"' "${ACTIONS}" 2>/dev/null)"
touch -t 202601010000 "${REPO}/.sounding/telemetry/sweep.lock"
sweep_tick
check "stale sweep lock: reclaimed and the sweep runs" 1 "$(sweeps)"
check "stale sweep lock: lock released after the run" no "$(exists "${REPO}/.sounding/telemetry/sweep.lock")"
check "stale sweep lock: success stamp written" yes \
    "$(exists "${REPO}/.sounding/telemetry/stamps/sweep-${TODAY}")"
rm -rf "${TMP}"

setup
printf '#!/bin/sh\ncase "$*" in *--sweep*) exec sleep 30 ;; esac\nexit 0\n' > "${TMP}/bin/uv"
sweep_tick TELEMETRY_SWEEP_TIMEOUT_SECS=1
check "a hung sweep is killed: lock released" no "$(exists "${REPO}/.sounding/telemetry/sweep.lock")"
check "a hung sweep is killed: no success stamp" no \
    "$(exists "${REPO}/.sounding/telemetry/stamps/sweep-${TODAY}")"
rm -rf "${TMP}"

# The retro left the board job on 2026-12-24: a board tick must never start one.
setup
stub_claude "${TMP}/bin/claude" "echo proposals > '${OUTPUT}'"
env -i HOME="${TMP}/home" PATH="${TMP}/bin:/usr/bin:/bin" \
    TELEMETRY_CRON_REPO_DIR="${REPO}" bash "${SCRIPT}" board 2>/dev/null
check "board tick: no retro spawn" 0 "$(calls)"
rm -rf "${TMP}"

# Each of facts, board and retro ends by refreshing loop-status.json, and a failure
# there must not fail the job.
setup
echo report > "${REPO}/.sounding/insights/${TODAY}-retro-R1.md"
printf '#!/bin/sh\necho "$*" >> "%s"\ncase "$*" in *loop-status*) exit 9 ;; esac\nexit 0\n' \
    "${CALLS}" > "${TMP}/bin/uv"
tick; code=$?
check "retro tick refreshes loop status" 1 "$(grep -c -- '--loop-status' "${CALLS}")"
check "a failed loop-status refresh does not fail the job" 0 "${code}"
rm -rf "${TMP}"

# The facts job graduates ledger rows after --facts, never after a failed --facts, and
# a failed graduation does not fail the job.
# Insights already ran today, so the tick's exit code is the steps' own.
facts() {
    mkdir -p "${REPO}/.sounding/telemetry/stamps"
    touch "${REPO}/.sounding/telemetry/stamps/insights-spawn-${TODAY}"
    env -i HOME="${TMP}/home" PATH="${TMP}/bin:/usr/bin:/bin" \
        TELEMETRY_CRON_REPO_DIR="${REPO}" bash "${SCRIPT}" facts 2>/dev/null
}
setup
printf '#!/bin/sh\necho "$*" >> "%s"\ncase "$*" in *--graduate*) exit 9 ;; esac\nexit 0\n' \
    "${CALLS}" > "${TMP}/bin/uv"
facts; code=$?
check "facts tick graduates ledger rows" 1 "$(grep -c -- '--graduate' "${CALLS}")"
check "graduation runs after --facts" "run telemetry --facts" \
    "$(grep -n -- '--facts\|--graduate' "${CALLS}" | head -1 | cut -d: -f2-)"
check "a failed graduation does not fail the job" 0 "${code}"
rm -rf "${TMP}"

setup
printf '#!/bin/sh\necho "$*" >> "%s"\ncase "$*" in *--facts*) exit 7 ;; esac\nexit 0\n' \
    "${CALLS}" > "${TMP}/bin/uv"
facts; code=$?
check "failed --facts: no graduation" 0 "$(grep -c -- '--graduate' "${CALLS}")"
check "failed --facts still fails the job" 7 "${code}"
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
