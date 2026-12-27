#!/usr/bin/env bash
# Telemetry scheduled run.
#
# Mirrors librarian tools/cartographer/cartographer-cron.sh @ aa3166e (GUA-93),
# facts mode only; the board and sweep modes are guacamayo's own.
#
#   facts  daily — capture session JSONL into the fact table. No API key, cheap.
#                  This is the one that matters: local JSONL rotates out in ~5
#                  days, so a missed window is history lost for good.
#                  Also starts /meta-insights unattended when due.
#   board  every 600s — snapshot open issues, PRs, and branch facts into
#                  .sounding/telemetry/board.json so /wake reads state instead
#                  of re-running gh sweeps. RunAtLoad so a reboot populates it
#                  immediately rather than leaving a 10-minute hole.
#   retro  daily — starts /meta-feedback unattended when the insights log is
#                  newer than the last feedback run, then /meta-retro when no
#                  retro report is newer than 7 days. Its own job since
#                  2026-12-24: a retro runs for minutes, and inside the board
#                  job it held up the board tick.
#   sweep  weekly — portfolio sweep: state + code review of every repo in
#                  repos.toml, digest to .sounding/sweeps/. The review runs the
#                  agent SDK on the plan, so ANTHROPIC_API_KEY is unset first.
#
# Scheduling is launchd, not crontab — cron does not fire while the Mac is asleep
# and silently skips the window; launchd re-fires on wake. See
# src/tools/jobs/com.wiseer.guacamayo.telemetry.plist and
# src/tools/jobs/com.wiseer.guacamayo.board.plist,
# src/tools/jobs/com.wiseer.guacamayo.retro.plist and
# src/tools/jobs/com.wiseer.guacamayo.sweep.plist (Ramsey loads them with
# src/tools/jobs/install-jobs.sh).
#
# An unattended skill run happens at most once a day. It counts only if its output
# file changed; anything else is a `failed` row in actions.jsonl. facts, board and
# retro each finish by rewriting .sounding/telemetry/loop-status.json, which the
# session-start nudge, /meta-wake and the dashboard read.
#
# Usage: telemetry-cron.sh [facts|board|retro|sweep]   (default: facts)

set -euo pipefail

MODE="${1:-facts}"

# Repo root is three levels up from src/tools/jobs/.
# TELEMETRY_CRON_REPO_DIR may override for testing (normally absent).
REPO_DIR="${TELEMETRY_CRON_REPO_DIR:-$(cd "$(dirname "$0")/../../.." && pwd)}"

# One log per mode, same convention as librarian even with a single mode today —
# a shared log file is how a daily failure gets buried (librarian #60).
case "${MODE}" in
    facts) LOG_NAME="telemetry-facts.log" ;;
    board) LOG_NAME="telemetry-board.log" ;;
    retro) LOG_NAME="telemetry-retro.log" ;;
    sweep) LOG_NAME="telemetry-sweep.log" ;;
    *)     LOG_NAME="telemetry-unknown.log" ;;
esac
LOG_FILE="${REPO_DIR}/logs/${LOG_NAME}"

mkdir -p "$(dirname "${LOG_FILE}")"
cd "${REPO_DIR}"

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*" >> "${LOG_FILE}"; }

log "--- run started (mode=${MODE}, repo=${REPO_DIR})"

# Source env vars — facts needs none today, but harmless and keeps the shape
# identical to the librarian script it mirrors.
if [ -f "${REPO_DIR}/.env" ]; then
    set -a
    # shellcheck source=/dev/null
    source "${REPO_DIR}/.env"
    set +a
fi

# Fail loudly to the log rather than dying silently: `set -e` would abort before
# the failure was ever recorded, which is how a broken cron job stays invisible.
run_step() {
    local label="$1"
    shift
    log "running: $*"
    if "$@" >> "${LOG_FILE}" 2>&1; then
        log "${label}: ok"
    else
        local code=$?
        log "${label}: FAILED (exit ${code})"
        return "${code}"
    fi
}

EXIT_CODE=0

case "${MODE}" in
    facts)
        run_step facts uv run telemetry --facts || EXIT_CODE=$?
        # The loop's one unattended change: move ledger rows whose verdict has held to
        # the ledger log (src/telemetry/graduation.py). It reads the verdicts --facts
        # just stored, so it is skipped when --facts failed. Never fails the job.
        if [ "${EXIT_CODE}" -eq 0 ]; then
            run_step graduate uv run telemetry --graduate || true
            # Store the 4- and 8-week rechecks of graduated rows that are due (#194).
            run_step recheck uv run telemetry --recheck --record || true
        fi
        ;;
    board)
        # --act enables the two idempotent auto-mutations (auto_close_merged,
        # auto_fix_label). DEFAULT OFF — proposals only until the actions log
        # shows proposal accuracy. To enable: uncomment the --act flag below
        # and reload the launchd plist. See GUA-119 step 6 and actions.jsonl.
        #
        # run_step board uv run telemetry --board --act || EXIT_CODE=$?
        run_step board uv run telemetry --board || EXIT_CODE=$?
        # A closed issue's card goes to Done. This is the board's built-in "Item closed"
        # workflow, which the API cannot switch on. It reads issue state and decides
        # nothing, so it is not behind --act. A failure is logged and never fails the tick.
        run_step sync_closed uv run telemetry --issue-status --sync-closed || true
        ;;
    retro) : ;;  # no step of its own: the spawn block below is the whole job
    sweep)
        # Plan auth only: a key sourced from .env would bill the review to the API.
        unset ANTHROPIC_API_KEY
        # Lockfile + once-per-day stamp: launchd re-fires a missed calendar slot on
        # wake, and a sweep reviews several repos — never two at once, never twice a day.
        SWEEP_DIR="${REPO_DIR}/.sounding/telemetry"
        SWEEP_LOCK="${SWEEP_DIR}/sweep.lock"
        SWEEP_STAMP="${SWEEP_DIR}/stamps/sweep-$(date '+%Y-%m-%d')"
        SWEEP_TIMEOUT_SECS="${TELEMETRY_SWEEP_TIMEOUT_SECS:-14400}"
        SWEEP_DECLINED=""
        mkdir -p "${SWEEP_DIR}/stamps"
        # A sweep killed mid-run (sleep, reboot, kill -9) leaves its lock behind, and a
        # bare mkdir then skipped every later sweep for good. The limit is longer than
        # the sweep's own timeout, so a live sweep's lock is never taken.
        if [ -d "${SWEEP_LOCK}" ] && find "${SWEEP_LOCK}" -maxdepth 0 -mmin +300 2>/dev/null | grep -q .; then
            log "sweep: stale lock (over 300m old), reclaiming"
            rmdir "${SWEEP_LOCK}" 2>/dev/null || true
        fi
        if [ -f "${SWEEP_STAMP}" ]; then
            log "sweep: already ran today (stamp exists), skipping"
        elif ! mkdir "${SWEEP_LOCK}" 2>/dev/null; then
            # Recorded below, once record_decline_once is defined: a skipped sweep
            # that leaves no row looks the same as a sweep that was never due.
            log "sweep: lockfile held, skipping"
            SWEEP_DECLINED="lockfile_held"
        else
            # Stamp only a sweep that finished: stamping first marked a failed sweep
            # as done, and it could not be rerun until the next day. The alarm bounds
            # a hung sweep, which would otherwise hold the lock until it went stale.
            if run_step sweep perl -e 'alarm shift; exec @ARGV or exit 127' \
                "${SWEEP_TIMEOUT_SECS}" uv run telemetry --sweep; then
                touch "${SWEEP_STAMP}"
            else
                EXIT_CODE=$?
            fi
            rmdir "${SWEEP_LOCK}"
        fi
        ;;
    *)
        log "unknown mode: ${MODE} (expected facts, board, retro or sweep)"
        exit 64
        ;;
esac

log "--- run finished (exit ${EXIT_CODE})"

# ---------------------------------------------------------------------------
# Headless skill spawns — shared by the insights and retro triggers below.
#
# 2026-12-17: launchd's PATH has no `claude`, so every spawn since 2026-11-20 exited
# 127 and was logged as "declined, claude exited 0" every 10 minutes. Hence:
#   - the CLI is resolved explicitly, and a missing CLI is its own failure reason;
#   - a failed spawn is `failed`, never `declined` (declined = a guard said no);
#   - success means the skill's output file changed, not just exit 0;
#   - a failure writes `<stamp>.failed`, so it is retried tomorrow, not next tick.
#     Delete that file to retry the same day.
TELEMETRY_DIR="${REPO_DIR}/.sounding/telemetry"
SPAWN_TIMEOUT_SECS="${TELEMETRY_SPAWN_TIMEOUT_SECS:-3600}"
# Bounds on every unattended spawn (#190). The alarm caps wall time; these cap turns
# and spend, and take away the tools no loop skill needs: a spawn proposes and writes
# its own log, it never commits, pushes, opens or merges a PR, files an issue or
# reaches the network. A spawn that hits a cap exits non-zero and is recorded `failed`.
SPAWN_MAX_TURNS="${TELEMETRY_SPAWN_MAX_TURNS:-150}"
SPAWN_MAX_BUDGET_USD="${TELEMETRY_SPAWN_MAX_BUDGET_USD:-10}"
# The tools a spawn has at all (#190). The three loop skills declare Read, Grep, Glob,
# Bash, Edit and Write; Skill lets one load. Nothing else exists for the spawn: no
# Agent, no web tool, and (--strict-mcp-config) no MCP server or account connector, so
# transcript text a spawn reads cannot steer it into mail, a drive or another agent.
# --disallowedTools then narrows Bash. Checked live on 2026-12-24 (CLI 2.1.358): a
# skill whose own `allowed-tools` names a denied command does not get it back.
SPAWN_TOOLS="${TELEMETRY_SPAWN_TOOLS:-Read,Grep,Glob,Edit,Write,Bash,Skill}"
SPAWN_DISALLOWED_TOOLS=(
    "Bash(git commit:*)" "Bash(git push:*)" "Bash(git -C * commit*)" "Bash(git -C * push*)"
    "Bash(gh pr create:*)" "Bash(gh pr merge:*)" "Bash(gh issue create:*)" "Bash(gh api:*)"
    "Bash(curl:*)" "Bash(wget:*)" "Bash(sudo:*)" "WebFetch" "WebSearch"
)

# Print the claude binary: explicit override, PATH, the standalone installer's
# location, then the newest copy bundled with the VS Code extension.
resolve_claude() {
    local candidate
    if [ -n "${TELEMETRY_CLAUDE_BIN:-}" ]; then
        candidate="${TELEMETRY_CLAUDE_BIN}"
    elif candidate="$(command -v claude)"; then
        :
    elif [ -x "${HOME}/.local/bin/claude" ]; then
        candidate="${HOME}/.local/bin/claude"
    else
        candidate="$(printf '%s\n' "${HOME}"/.vscode/extensions/anthropic.claude-code-*/resources/native-binary/claude \
            | sort -V | tail -1)"
    fi
    [ -x "${candidate}" ] && printf '%s\n' "${candidate}"
}

# record_spawn ACTION OUTCOME REASON EVIDENCE_JSON
# jq encodes the row, so a quote or newline in REASON cannot break the line. Evidence
# that is not JSON is kept as a string: a row with odd evidence beats a missing row.
record_spawn() {
    local ts row
    ts="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
    row="$(jq -cn --arg ts "${ts}" --arg action "$1" --arg outcome "$2" --arg reason "$3" \
        --argjson evidence "$4" \
        '{ts: $ts, action: $action, outcome: $outcome, reason: $reason, evidence: $evidence}' \
        2>/dev/null)" \
        || row="$(jq -cn --arg ts "${ts}" --arg action "$1" --arg outcome "$2" --arg reason "$3" \
            --arg evidence "$4" \
            '{ts: $ts, action: $action, outcome: $outcome, reason: $reason, evidence: $evidence}')"
    printf '%s\n' "${row}" >> "${TELEMETRY_DIR}/actions.jsonl"
}

# record_decline_once ACTION REASON EVIDENCE_JSON STAMP — one row per reason per day.
# A job may fire many times a day; a row per run buried every real decision.
record_decline_once() {
    if [ ! -f "$4.declined-$2" ]; then
        touch "$4.declined-$2"
        record_spawn "$1" declined "$2" "$3"
    fi
}

if [ -n "${SWEEP_DECLINED:-}" ]; then
    record_decline_once sweep "${SWEEP_DECLINED}" '{"lock": "sweep.lock"}' "${SWEEP_STAMP}"
fi

# tree_state — what git sees of the working tree: HEAD, the status list, and a checksum
# of the diff (a second edit to an already-modified file leaves the status list as it
# was). A spawn's own outputs are under .sounding/ and logs/, and the page `telemetry
# --facts` fills is data/dashboard.html: all git-ignored, so they never show here. The
# tracked docs/dashboard.html is the sample page, and a spawn that changes it has failed.
# Prints nothing outside a git checkout, which turns the check off.
SPAWN_TREE_PATHS=(.)
tree_state() {
    git -C "${REPO_DIR}" rev-parse --is-inside-work-tree > /dev/null 2>&1 || return 0
    git -C "${REPO_DIR}" rev-parse HEAD 2>/dev/null || true
    git -C "${REPO_DIR}" status --porcelain --untracked-files=all -- "${SPAWN_TREE_PATHS[@]}" \
        2>/dev/null || true
    { git -C "${REPO_DIR}" diff HEAD -- "${SPAWN_TREE_PATHS[@]}" 2>/dev/null || true; } | cksum
}

# run_skill PROMPT OUTPUT_FILE — sets SPAWN_ERROR; returns 0 only if this run changed
# OUTPUT_FILE and nothing git tracks or would track. ANTHROPIC_API_KEY is dropped so the
# spawn runs on the plan, and CLAUDECODE so a run started by hand from inside a Claude Code
# session does not start the child as a nested session (launchd never sets it). The alarm
# bounds a hung CLI, which would otherwise block every later launchd tick.
run_skill() {
    local prompt="$1" output="$2" bin before tree_before tree_after changed code=0
    SPAWN_ERROR=""
    if ! bin="$(resolve_claude)"; then
        SPAWN_ERROR="claude CLI not found"
        return 127
    fi
    before="$(cksum "${output}" 2>/dev/null || true)"
    tree_before="$(tree_state)"
    env -u ANTHROPIC_API_KEY -u CLAUDECODE perl -e 'alarm shift; exec @ARGV or exit 127' "${SPAWN_TIMEOUT_SECS}" \
        "${bin}" -p "${prompt}" --model sonnet \
        --max-turns "${SPAWN_MAX_TURNS}" --max-budget-usd "${SPAWN_MAX_BUDGET_USD}" \
        --tools "${SPAWN_TOOLS}" --strict-mcp-config \
        --disallowedTools "${SPAWN_DISALLOWED_TOOLS[@]}" \
        < /dev/null >> "${LOG_FILE}" 2>&1 || code=$?
    if [ "${code}" -ne 0 ]; then
        SPAWN_ERROR="claude exited ${code}"
        [ "${code}" -ne 142 ] || SPAWN_ERROR="claude timed out after ${SPAWN_TIMEOUT_SECS}s"
    elif [ "$(cksum "${output}" 2>/dev/null || true)" = "${before}" ]; then
        SPAWN_ERROR="claude exited 0 but wrote no output"
        code=1
    fi
    # "Propose-only" is a sentence in the prompt (#190). This is the check behind it: a
    # spawn that committed, or edited or added a file outside its output, is `failed`
    # whatever it wrote. A person editing the repo during the spawn trips it too; the
    # reason lists what changed so the two can be told apart.
    tree_after="$(tree_state)"
    if [ "${tree_after}" != "${tree_before}" ]; then
        changed="$(diff <(printf '%s\n' "${tree_before}") <(printf '%s\n' "${tree_after}") \
            | sed -n 's/^> *//p' | tr '\n' ',' | cut -c1-300 || true)"
        SPAWN_ERROR="${SPAWN_ERROR:+${SPAWN_ERROR}; }the working tree changed during the spawn: ${changed%,}"
        [ "${code}" -ne 0 ] || code=1
    fi
    return "${code}"
}

# spawn_skill ACTION PROMPT OUTPUT_FILE STAMP REASON EVIDENCE_JSON — the guarded spawn.
# Caller holds the lock.
spawn_skill() {
    local action="$1" prompt="$2" output="$3" stamp="$4" reason="$5" evidence="$6" code=0
    if [ -f "${stamp}" ]; then
        log "${action}: already ran today (stamp exists), skipping"
        record_decline_once "${action}" already_ran_today "${evidence}" "${stamp}"
    elif [ -f "${stamp}.failed" ]; then
        log "${action}: already failed today, not retrying (delete ${stamp}.failed to retry)"
    else
        log "${action}: spawning (${reason})"
        run_skill "${prompt}" "${output}" || code=$?
        if [ "${code}" -eq 0 ]; then
            touch "${stamp}"
            log "${action}: ok, wrote ${output}"
            record_spawn "${action}" acted "${reason}" "${evidence}"
        else
            printf '%s\n' "${SPAWN_ERROR}" > "${stamp}.failed"
            log "${action}: FAILED — ${SPAWN_ERROR}"
            record_spawn "${action}" failed "${SPAWN_ERROR}" "${evidence}"
            [ "${EXIT_CODE}" -ne 0 ] || EXIT_CODE="${code}"
        fi
    fi
}

# ---------------------------------------------------------------------------
# Insights auto-trigger (GUA-138 Session B; headless spawn added GUA-150 step 1)
#
# After each facts run: check two conditions against the live workspace. When
# either is true, write the marker (still consumed by the next manual
# /meta-grow or /meta-wake) AND spawn `claude -p "/meta-insights"` headlessly,
# with the same guards as the retro spawn below: lockfile + once-per-day stamp +
# spawn_insights row in actions.jsonl. The stamp bounds token cost to at most
# one spawn per day.
#
# Conditions (either → trigger):
#   1. growth.md has ≥ 3 entries and changed since insights-log.md was last written
#   2. insights-log.md last run date is > 3 days ago (staleness signal)
#
# To disable: set INSIGHTS_TRIGGER_ENABLED= (empty string) below.
INSIGHTS_TRIGGER_ENABLED=1
INSIGHTS_MARKER="${TELEMETRY_DIR}/insights-due.marker"
INSIGHTS_LOCK="${TELEMETRY_DIR}/insights-spawn.lock"
INSIGHTS_LOG="${REPO_DIR}/logs/insights-auto.log"
GROWTH_FILE="${REPO_DIR}/.sounding/growth/growth.md"
INSIGHTS_LOG_FILE="${REPO_DIR}/.sounding/insights/insights-log.md"
INSIGHTS_PROMPT="/meta-insights Unattended run with no API key: use the cartographer --dry-run path, \
then add the dated section to ${INSIGHTS_LOG_FILE}. Edit no other file and do not commit."
INSIGHTS_STAMP_DIR="${TELEMETRY_DIR}/stamps"
INSIGHTS_STAMP="${INSIGHTS_STAMP_DIR}/insights-spawn-$(date '+%Y-%m-%d')"

if [ "${INSIGHTS_TRIGGER_ENABLED:-}" = "1" ] && [ "${MODE}" = "facts" ]; then
    mkdir -p "$(dirname "${INSIGHTS_LOG}")"

    # --- Condition 1: growth count ---
    growth_count=0
    if [ -f "${GROWTH_FILE}" ]; then
        # `|| true`, not `|| echo 0`: grep -c already prints 0 on no match while
        # exiting 1, so `|| echo 0` would yield the two-line value "0\n0" and
        # corrupt the JSON evidence below.
        growth_count="$(grep -cE '^[0-9]{4}-[0-9]{2}-[0-9]{2}' "${GROWTH_FILE}" 2>/dev/null || true)"
        growth_count="${growth_count:-0}"
    fi

    # --- Condition 2: insights staleness ---
    insights_stale=0
    insights_last_date=""
    if [ -f "${INSIGHTS_LOG_FILE}" ]; then
        insights_last_date="$(grep -oE '^## [0-9]{4}-[0-9]{2}-[0-9]{2}' "${INSIGHTS_LOG_FILE}" \
            | grep -oE '[0-9]{4}-[0-9]{2}-[0-9]{2}' | sort -r | head -1)"
        if [ -n "${insights_last_date}" ]; then
            # Days since last insights run (BSD date first, then GNU for CI)
            last_ts="$(date -j -f '%Y-%m-%d' "${insights_last_date}" '+%s' 2>/dev/null \
                || date -d "${insights_last_date}" '+%s' 2>/dev/null || echo 0)"
            now_ts="$(date '+%s')"
            days_stale=$(( (now_ts - last_ts) / 86400 ))
            if [ "${days_stale}" -gt 3 ] 2>/dev/null; then
                insights_stale=1
            fi
        else
            # No parseable date — treat as stale
            insights_stale=1
            days_stale="unknown"
        fi
    else
        insights_stale=1
        days_stale="no file"
    fi

    echo "$(date '+%Y-%m-%d %H:%M:%S') insights-trigger: growth_count=${growth_count} insights_last=${insights_last_date:-none} insights_stale=${insights_stale}" >> "${INSIGHTS_LOG}"

    # Determine trigger reason. Growth counts only while it holds entries the last
    # insights run has not seen: growth.md is cleared by /meta-dream alone, so a
    # standing count of 3 spawned a run every day from 2026-12-17 to 12-24 on the
    # same three August entries.
    trigger_reason=""
    if [ "${growth_count}" -ge 3 ] 2>/dev/null \
        && { [ ! -f "${INSIGHTS_LOG_FILE}" ] || [ "${GROWTH_FILE}" -nt "${INSIGHTS_LOG_FILE}" ]; }; then
        trigger_reason="growth_count=${growth_count} (>=3, new since last insights)"
    fi
    if [ "${insights_stale}" = "1" ]; then
        stale_suffix=" days_stale=${days_stale:-unknown}"
        if [ -n "${trigger_reason}" ]; then
            trigger_reason="${trigger_reason}; stale${stale_suffix}"
        else
            trigger_reason="staleness${stale_suffix}"
        fi
    fi

    if [ -n "${trigger_reason}" ]; then
        insights_evidence="{\"growth_count\":${growth_count},\"insights_stale\":${insights_stale}}"
        # Reclaim a stale lock first (2026-11-20: insights-spawn.lock sat from
        # 2026-08-21 to 2026-11-20 after a killed run, declining every spawn since).
        # A lock older than 2h cannot belong to a live `claude -p`.
        if [ -d "${INSIGHTS_LOCK}" ] && find "${INSIGHTS_LOCK}" -maxdepth 0 -mmin +120 2>/dev/null | grep -q .; then
            echo "$(date '+%Y-%m-%d %H:%M:%S') insights-trigger: reclaiming stale lockfile (>120 min)" >> "${INSIGHTS_LOG}"
            rmdir "${INSIGHTS_LOCK}" 2>/dev/null || true
        fi
        # Acquire lockfile (non-blocking mkdir) — guards both the marker write
        # and the headless spawn against a concurrent facts run.
        if ! mkdir "${INSIGHTS_LOCK}" 2>/dev/null; then
            echo "$(date '+%Y-%m-%d %H:%M:%S') insights-trigger: lockfile held, skipping" >> "${INSIGHTS_LOG}"
            record_spawn spawn_insights declined lockfile_held "${insights_evidence}"
        else
            ts="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
            # Write marker for /meta-grow or /meta-wake to consume (manual path
            # stays intact — the spawn below is the automated path)
            printf 'reason: %s\ntimestamp: %s\ngrowth_count: %s\ninsights_last: %s\n' \
                "${trigger_reason}" "${ts}" "${growth_count}" "${insights_last_date:-none}" \
                > "${INSIGHTS_MARKER}"
            echo "$(date '+%Y-%m-%d %H:%M:%S') insights-trigger: marker written (${trigger_reason})" >> "${INSIGHTS_LOG}"

            # Headless spawn (GUA-150 step 1) — once-per-day stamp bounds cost
            mkdir -p "${INSIGHTS_STAMP_DIR}"
            spawn_skill spawn_insights "${INSIGHTS_PROMPT}" "${INSIGHTS_LOG_FILE}" \
                "${INSIGHTS_STAMP}" "${trigger_reason}" "${insights_evidence}"
            rmdir "${INSIGHTS_LOCK}"
        fi
    else
        echo "$(date '+%Y-%m-%d %H:%M:%S') insights-trigger: no trigger (growth=${growth_count}, stale=${insights_stale})" >> "${INSIGHTS_LOG}"
    fi
fi

# ---------------------------------------------------------------------------
# Unattended feedback spawn (2026-12-24): the stage between insights and retro.
#
# /meta-feedback checks each claim in the insights log against the raw transcripts
# and writes a verdict per claim. Until now only a person ran it, so the unattended
# retro read claims nobody had checked: on 2026-11-20 and 2026-12-24 about half the
# claims it was given were mis-framed.
#
# Due when the insights log has a dated section newer than the last feedback run.
# That is the only rule. It runs in the retro job, before the retro spawn, so a retro
# that starts in the same tick reads today's verdicts. It is skipped while an
# insights spawn holds its lock: the log is still being written.
#
# The verdicts are advice, like the judge's labels. The run writes the feedback log
# and nothing else, and a failed run never stops the retro: the retro prompt tells it
# to say when the record is older than the claims.
#
# To disable: comment out the FEEDBACK_SPAWN_ENABLED line below.
FEEDBACK_SPAWN_ENABLED=1
FEEDBACK_LOCK="${TELEMETRY_DIR}/feedback-spawn.lock"
FEEDBACK_STAMP="${TELEMETRY_DIR}/stamps/feedback-spawn-$(date '+%Y-%m-%d')"
FEEDBACK_LOG_FILE="${TELEMETRY_DIR}/feedback-log.md"
FEEDBACK_PROMPT="/meta-feedback Unattended run: nobody can answer or approve anything. \
Follow the section 'Unattended run' in ${REPO_DIR}/.claude/skills/meta-feedback/SKILL.md \
(read that file if the skill did not load). Verify the claims in the newest dated section of \
${INSIGHTS_LOG_FILE}, then add one section headed '# Feedback Run — $(date '+%Y-%m-%d') (unattended)' \
at the top of ${FEEDBACK_LOG_FILE}. Create or edit no other file, start no agent, create no \
issue, and do not commit."

# newest_date FILE PATTERN — the latest YYYY-MM-DD among the lines matching PATTERN.
# Prints nothing, and still returns 0, for a missing file or no match: under
# `set -e -o pipefail` a failed grep here would end the job before the retro.
newest_date() {
    { grep -oE "$2" "$1" 2>/dev/null || true; } \
        | { grep -oE '[0-9]{4}-[0-9]{2}-[0-9]{2}' || true; } | sort | tail -1
}

if [ "${FEEDBACK_SPAWN_ENABLED:-}" = "1" ] && [ "${MODE}" = "retro" ]; then
    feedback_insights_date="$(newest_date "${INSIGHTS_LOG_FILE}" '^## [0-9]{4}-[0-9]{2}-[0-9]{2}')"
    feedback_last_date="$(newest_date "${FEEDBACK_LOG_FILE}" '^# Feedback Run [^0-9]*[0-9]{4}-[0-9]{2}-[0-9]{2}')"
    feedback_evidence="$(jq -cn --arg insights "${feedback_insights_date}" --arg feedback "${feedback_last_date}" \
        '{insights_last: (if $insights == "" then null else $insights end),
          feedback_last: (if $feedback == "" then null else $feedback end)}')"
    if [ -z "${feedback_insights_date}" ]; then
        log "feedback-spawn: not due, the insights log has no dated section"
    # ISO dates sort as text, so a string comparison is a date comparison.
    elif [ -n "${feedback_last_date}" ] && [ ! "${feedback_insights_date}" \> "${feedback_last_date}" ]; then
        log "feedback-spawn: not due (insights ${feedback_insights_date}, feedback ${feedback_last_date})"
    elif [ -d "${INSIGHTS_LOCK}" ] && ! find "${INSIGHTS_LOCK}" -maxdepth 0 -mmin +120 2>/dev/null | grep -q .; then
        log "feedback-spawn: an insights run is in progress, skipping until the next run"
    else
        log "feedback-spawn: due (insights ${feedback_insights_date}, feedback ${feedback_last_date:-never})"
        if [ -d "${FEEDBACK_LOCK}" ] && find "${FEEDBACK_LOCK}" -maxdepth 0 -mmin +120 2>/dev/null | grep -q .; then
            log "feedback-spawn: reclaiming stale lockfile (>120 min)"
            rmdir "${FEEDBACK_LOCK}" 2>/dev/null || true
        fi
        if ! mkdir "${FEEDBACK_LOCK}" 2>/dev/null; then
            log "feedback-spawn: lockfile held, skipping"
            record_spawn spawn_feedback declined lockfile_held "${feedback_evidence}"
        else
            mkdir -p "${TELEMETRY_DIR}/stamps"
            # A failed feedback run must not fail the job or hold back the retro.
            feedback_exit_before="${EXIT_CODE}"
            spawn_skill spawn_feedback "${FEEDBACK_PROMPT}" "${FEEDBACK_LOG_FILE}" \
                "${FEEDBACK_STAMP}" insights_newer_than_feedback "${feedback_evidence}"
            EXIT_CODE="${feedback_exit_before}"
            rmdir "${FEEDBACK_LOCK}"
        fi
    fi
fi

# ---------------------------------------------------------------------------
# Unattended retro spawn (GUA-119 sub-issue C; own job and age rule only, #187)
#
# A retro is due when no retro report, manual or unattended, is newer than 7 days.
# That is the only rule. Until 2026-12-24 a second rule compared retro_due with
# retro_acked in cascade-state.json, but the hook that wrote those counters was
# removed and their values have not moved since 2026-09-01.
# When due: acquire a lockfile and a once-per-day stamp, then spawn /meta-retro
# via `claude -p`.
#
# /meta-retro is propose-only and normally waits for approval in chat. Unattended there
# is nobody to ask, so the prompt stops it after Step 4 and sends the proposals to
# RETRO_OUTPUT for Ramsey to review. That report is itself under 7 days old, so no new
# retro starts while it is: proposals get a week before the next run adds to them.
#
# To disable: comment out the RETRO_SPAWN_ENABLED line below.
RETRO_SPAWN_ENABLED=1
RETRO_LOCK="${TELEMETRY_DIR}/retro-spawn.lock"
RETRO_STAMP_DIR="${TELEMETRY_DIR}/stamps"
RETRO_STAMP="${RETRO_STAMP_DIR}/retro-spawn-$(date '+%Y-%m-%d')"
RETRO_OUTPUT_DIR="${REPO_DIR}/.sounding/insights"
RETRO_OUTPUT="${RETRO_OUTPUT_DIR}/$(date '+%Y-%m-%d')-retro-auto.md"
RETRO_PROMPT="/meta-retro Unattended run: nobody can approve anything. Do steps 0-4 only. \
Before step 1, read the newest '# Feedback Run' section of ${TELEMETRY_DIR}/feedback-log.md: \
give each finding a 'Feedback verdict:' line with that run's verdict on its claim or 'not checked', \
propose no enforcement for a claim it marked PHANTOM or INVERTED, and if that run is older than \
the newest section of the insights log, say so in the report's first line. \
Write the findings and proposed diffs to ${RETRO_OUTPUT} and create or edit no other file. \
Do not apply diffs, do not create issues, do not change the ledger, and do not commit."

if [ "${RETRO_SPAWN_ENABLED:-}" = "1" ] && [ "${MODE}" = "retro" ]; then
    if find "${RETRO_OUTPUT_DIR}" -name '*-retro*.md' -mtime -7 2>/dev/null | grep -q .; then
        log "retro-spawn: not due, a report is under 7 days old"
    else
        retro_reason=no_report_in_7_days
        # The newest report by name: every report name starts with its date.
        newest_report="$(find "${RETRO_OUTPUT_DIR}" -name '*-retro*.md' 2>/dev/null | sort | tail -1)"
        retro_evidence="$(jq -cn --arg report "$(basename "${newest_report:-}")" \
            '{newest_report: (if $report == "" then null else $report end)}')"
        log "retro-spawn: due (${retro_reason}, newest report: ${newest_report:-none})"
        # Reclaim a stale lock (>120 min cannot be a live spawn) — see the
        # insights block above for the 2026-08-21 incident this guards against.
        if [ -d "${RETRO_LOCK}" ] && find "${RETRO_LOCK}" -maxdepth 0 -mmin +120 2>/dev/null | grep -q .; then
            log "retro-spawn: reclaiming stale lockfile (>120 min)"
            rmdir "${RETRO_LOCK}" 2>/dev/null || true
        fi
        # Acquire lockfile (exclusive, non-blocking)
        if ! mkdir "${RETRO_LOCK}" 2>/dev/null; then
            log "retro-spawn: lockfile held, skipping"
            record_spawn spawn_retro declined lockfile_held "${retro_evidence}"
        else
            mkdir -p "${RETRO_STAMP_DIR}" "${RETRO_OUTPUT_DIR}"
            spawn_skill spawn_retro "${RETRO_PROMPT}" "${RETRO_OUTPUT}" \
                "${RETRO_STAMP}" "${retro_reason}" "${retro_evidence}"
            rmdir "${RETRO_LOCK}"
        fi
    fi
fi

# ---------------------------------------------------------------------------
# Judge the newest retro report's proposals (#182, src/telemetry/retro_judge.py): one
# small Haiku call pair per finding that has no label and no decision yet, so a day
# with nothing new makes no call. It labels findings for the wake list and applies
# nothing. Never changes the exit code; a failure is a `failed` row in actions.jsonl.
if [ "${MODE}" = "retro" ]; then
    run_step judge-proposals uv run telemetry --judge-proposals || true
fi

# ---------------------------------------------------------------------------
# Loop status. Rewritten after the spawns above so it shows what they just did.
# Never changes the exit code: a job must not fail on its own report.
case "${MODE}" in
    facts | board | retro)
        run_step loop-status uv run telemetry --loop-status || true
        ;;
esac

exit "${EXIT_CODE}"
