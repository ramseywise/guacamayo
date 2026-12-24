#!/usr/bin/env bash
# Tests for scripts/weekly-report.sh. Run: bash tests/test_weekly_report.sh
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
FAILED=0

cat > "$WORK/build.sh" <<'EOF'
#!/usr/bin/env bash
echo built >> "$(dirname "$0")/built"
EOF
chmod +x "$WORK/build.sh"

check() {
    if [[ "$2" == "$3" ]]; then echo "ok   $1"; else echo "FAIL $1: wanted '$3', got '$2'"; FAILED=1; fi
}

run() {
    RUN_LOG="$WORK/runs.md" TODAY="$1" BUILD="$WORK/build.sh" bash "$ROOT/scripts/weekly-report.sh"
}

printf '## Run 2026-03-01\n' > "$WORK/runs.md"

out=$(run 2026-03-05)
check "not due inside 7 days" "$out" "weekly-report: last run 2026-03-01, not due"
check "nothing built" "$(cat "$WORK/built" 2>/dev/null | wc -l | tr -d ' ')" "0"

out=$(run 2026-03-09 | tail -1)
check "due after 7 days" "$out" "weekly-report: done"
check "built once" "$(wc -l < "$WORK/built" | tr -d ' ')" "1"
check "run recorded" "$(tail -1 "$WORK/runs.md")" "## Run 2026-03-09"

exit "$FAILED"
