#!/usr/bin/env bash
# src/tools/check_tracked_private.sh — fail if a local-only file is tracked.
#
# This is a PUBLIC repo. The pre-commit hooks no-sounding-staged and no-dotenv-staged
# stop these files at commit time, but only on a machine where `pre-commit install`
# ran and only without --no-verify. CI runs this over the tracked tree, so a file that
# got past the hook fails the build. Keep the patterns the same as the hooks'.
#
# Usage: src/tools/check_tracked_private.sh [REPO_DIR]
set -uo pipefail

cd "${1:-$(dirname "$0")/../..}" || exit 2
if ! tracked="$(git ls-files)"; then
    echo "check_tracked_private: git ls-files failed" >&2
    exit 2
fi

sounding="$(printf '%s\n' "${tracked}" | grep -E '^\.sounding/' \
    | grep -vE '^\.sounding/(queue\.md|refs/.*)$' || true)"
dotenv="$(printf '%s\n' "${tracked}" | grep -E '(^|/)\.env(\..*)?$' \
    | grep -vE '(^|/)\.env\.(example|sample|template)$' || true)"
private_docs="$(printf '%s\n' "${tracked}" | grep -E '^\.claude/docs/(plans|reviews)/' || true)"

status=0
report() {  # report LABEL FILES
    [ -n "$2" ] || return 0
    echo "Tracked but local-only ($1):" >&2
    printf '%s\n' "$2" | sed 's/^/  /' >&2
    status=1
}
report ".sounding/ allows only queue.md and refs/" "${sounding}"
report ".env files" "${dotenv}"
report ".claude/docs/plans and reviews" "${private_docs}"
[ "${status}" -eq 0 ] && echo "check_tracked_private: ok"
exit "${status}"
