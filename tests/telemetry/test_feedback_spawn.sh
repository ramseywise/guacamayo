#!/usr/bin/env bash
# tests/telemetry/test_feedback_spawn.sh — Shell-level tests for the unattended feedback spawn.
#
# Tests:
#   (a) insights newer than the last feedback run → one spawn, before the retro spawn
#   (b) feedback as new as insights → no spawn
#   (c) feedback log missing, insights present → spawn
#   (d) no insights log → no spawn
#   (e) lockfile held → no spawn, one declined row
#   (f) an insights run in progress → no spawn
#   (g) a failed feedback run → failed row, the retro still starts, the job exits 0
#   (h) facts and board modes → no spawn
#   (i) second run the same day → no second spawn
#
# The stub `claude` records its argv to a file; we assert on it.
# Run: bash tests/telemetry/test_feedback_spawn.sh

# -e is omitted on purpose: grep exits 1 on no match, and each assertion checks its own result.
set -uo pipefail

REPO_SRC="$(cd "$(dirname "$0")/../.." && pwd)"
SCRIPT="${REPO_SRC}/src/tools/jobs/telemetry-cron.sh"

PASS=0
FAIL=0
pass() { echo "PASS: $1"; PASS=$((PASS + 1)); }
fail() { echo "FAIL: $1"; FAIL=$((FAIL + 1)); }

count_in() {
    local n
    [ -f "$1" ] || { echo 0; return; }
    n="$(grep -cF "$2" "$1" 2>/dev/null)" || n=0
    echo "${n}"
}

expect() {  # expect LABEL ACTUAL WANTED
    if [ "$2" = "$3" ]; then pass "$1"; else fail "$1 (got $2, wanted $3; actions: $(cat "${ACTIONS_LOG}" 2>/dev/null))"; fi
}

setup() {
    TEST_TMP="$(mktemp -d)"
    FAKE_REPO="${TEST_TMP}/repo"
    TELEMETRY_DIR="${FAKE_REPO}/.sounding/telemetry"
    INSIGHTS_LOG="${FAKE_REPO}/.sounding/insights/insights-log.md"
    FEEDBACK_LOG="${TELEMETRY_DIR}/feedback-log.md"
    ACTIONS_LOG="${TELEMETRY_DIR}/actions.jsonl"
    CLAUDE_ARGV_LOG="${TEST_TMP}/claude-argv.log"
    STUB_BIN="${TEST_TMP}/bin"
    mkdir -p "${FAKE_REPO}/logs" "${TELEMETRY_DIR}/stamps" "${FAKE_REPO}/.sounding/insights" "${STUB_BIN}"
    touch "${CLAUDE_ARGV_LOG}"

    # Stub claude: record argv, then write the output the named skill owns.
    # FEEDBACK_STUB_FAILS=1 makes the feedback run exit 1 and write nothing.
    cat > "${STUB_BIN}/claude" <<STUB
#!/usr/bin/env bash
echo "\$@" >> "${CLAUDE_ARGV_LOG}"
case "\$*" in
    */meta-feedback*)
        [ "\${FEEDBACK_STUB_FAILS:-}" = "1" ] && exit 1
        printf '# Feedback Run — %s (unattended)\n\n' "\$(date +%Y-%m-%d)" > "${FEEDBACK_LOG}.new"
        cat "${FEEDBACK_LOG}" >> "${FEEDBACK_LOG}.new" 2>/dev/null
        mv "${FEEDBACK_LOG}.new" "${FEEDBACK_LOG}"
        ;;
    */meta-retro*) echo "proposals" > "${FAKE_REPO}/.sounding/insights/\$(date +%Y-%m-%d)-retro-auto.md" ;;
esac
exit 0
STUB
    printf '#!/usr/bin/env bash\nexit 0\n' > "${STUB_BIN}/uv"
    chmod +x "${STUB_BIN}/claude" "${STUB_BIN}/uv"
}

teardown() { rm -rf "${TEST_TMP}"; }

run_mode() {
    TELEMETRY_CRON_REPO_DIR="${FAKE_REPO}" PATH="${STUB_BIN}:${PATH}" \
        bash "${SCRIPT}" "$1" 2>/dev/null
}

insights_on() { printf '## %s\n\nclaims\n' "$1" > "${INSIGHTS_LOG}"; }
feedback_on() { printf '# Feedback Run — %s\n\nverdicts\n' "$1" > "${FEEDBACK_LOG}"; }
# A retro report under 7 days old keeps the retro spawn out of a test.
recent_retro() { echo "report" > "${FAKE_REPO}/.sounding/insights/2026-01-01-retro-R1.md"; }

feedback_calls() { count_in "${CLAUDE_ARGV_LOG}" "/meta-feedback"; }

test_due_spawns_before_retro() {
    setup
    insights_on 2026-12-24
    feedback_on 2026-12-20
    run_mode retro
    expect "(a) insights newer than feedback → one feedback spawn" "$(feedback_calls)" 1
    expect "(a) one acted spawn_feedback row" \
        "$(grep -c '"action":"spawn_feedback","outcome":"acted"' "${ACTIONS_LOG}")" 1
    expect "(a) the row records both dates" \
        "$(count_in "${ACTIONS_LOG}" '"insights_last":"2026-12-24","feedback_last":"2026-12-20"')" 1
    expect "(a) feedback runs before the retro" \
        "$(grep -n 'meta-' "${CLAUDE_ARGV_LOG}" | head -1 | grep -c 'meta-feedback')" 1
    expect "(a) the retro is told to read the feedback record" \
        "$(grep 'meta-retro' "${CLAUDE_ARGV_LOG}" | grep -c 'Feedback verdict')" 1
    expect "(a) the lock is released" "$([ -d "${TELEMETRY_DIR}/feedback-spawn.lock" ] && echo held || echo free)" free
    teardown
}

test_current_feedback_no_spawn() {
    setup
    insights_on 2026-12-24
    feedback_on 2026-12-24
    recent_retro
    run_mode retro
    expect "(b) feedback as new as insights → no spawn" "$(feedback_calls)" 0
    expect "(b) not due is not a decision: no row" "$(count_in "${ACTIONS_LOG}" spawn_feedback)" 0
    teardown
}

test_never_run_spawns() {
    setup
    insights_on 2026-12-24
    recent_retro
    run_mode retro
    expect "(c) no feedback log → spawn" "$(feedback_calls)" 1
    expect "(c) feedback_last is null in the row" "$(count_in "${ACTIONS_LOG}" '"feedback_last":null')" 1
    teardown
}

test_no_insights_no_spawn() {
    setup
    recent_retro
    run_mode retro
    expect "(d) no insights log → no spawn" "$(feedback_calls)" 0
    teardown
}

test_lock_held_no_spawn() {
    setup
    insights_on 2026-12-24
    recent_retro
    mkdir -p "${TELEMETRY_DIR}/feedback-spawn.lock"
    run_mode retro
    expect "(e) lockfile held → no spawn" "$(feedback_calls)" 0
    expect "(e) one declined row" "$(count_in "${ACTIONS_LOG}" 'lockfile_held')" 1
    teardown
}

test_insights_in_progress_no_spawn() {
    setup
    insights_on 2026-12-24
    recent_retro
    mkdir -p "${TELEMETRY_DIR}/insights-spawn.lock"
    run_mode retro
    expect "(f) insights run in progress → no spawn" "$(feedback_calls)" 0
    teardown
}

test_failure_does_not_stop_the_retro() {
    setup
    insights_on 2026-12-24
    FEEDBACK_STUB_FAILS=1 run_mode retro
    local code=$?
    expect "(g) failed feedback run is a failed row" \
        "$(grep -c '"action":"spawn_feedback","outcome":"failed"' "${ACTIONS_LOG}")" 1
    expect "(g) the retro still starts" "$(count_in "${CLAUDE_ARGV_LOG}" "/meta-retro")" 1
    expect "(g) the job exits 0" "${code}" 0
    printf '' > "${CLAUDE_ARGV_LOG}"
    run_mode retro
    expect "(g) no retry the same day" "$(feedback_calls)" 0
    teardown
}

test_other_modes_no_spawn() {
    setup
    insights_on 2026-12-24
    feedback_on 2026-12-24   # keeps the facts-mode insights trigger's own spawn out of the count
    insights_on 2026-12-25
    run_mode board
    expect "(h) board mode → no feedback spawn" "$(feedback_calls)" 0
    run_mode facts
    expect "(h) facts mode → no feedback spawn" "$(feedback_calls)" 0
    teardown
}

test_second_run_same_day_no_spawn() {
    setup
    # Dated tomorrow, so it is still newer than the run the stub writes today.
    insights_on 2099-01-01
    recent_retro
    run_mode retro
    run_mode retro
    expect "(i) two runs in a day → one spawn" "$(feedback_calls)" 1
    teardown
}

test_due_spawns_before_retro
test_current_feedback_no_spawn
test_never_run_spawns
test_no_insights_no_spawn
test_lock_held_no_spawn
test_insights_in_progress_no_spawn
test_failure_does_not_stop_the_retro
test_other_modes_no_spawn
test_second_run_same_day_no_spawn

echo ""
echo "Results: ${PASS} passed, ${FAIL} failed"
[ "${FAIL}" -eq 0 ]
