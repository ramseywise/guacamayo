#!/bin/bash
# hygiene.sh — Cross-repo branch cleanup + staging verification.
# Called by: make hygiene (preview) and make hygiene-apply (deletes).
# Prunes stale remote refs, lists merged/empty branches, reports staged changes.
# A preview by default: remote branches are deleted only with --apply.
set -euo pipefail

APPLY=0
case "${1:-}" in
  "" | --dry-run) ;;  # --dry-run is the default; accepted so old invocations still work
  --apply) APPLY=1 ;;
  *)
    echo "usage: hygiene.sh [--apply]   (no flag = preview, nothing deleted)" >&2
    exit 2
    ;;
esac
if [ "$APPLY" -eq 1 ]; then VERB="DELETE"; else VERB="WOULD DELETE"; fi
GUACAMAYO="$(cd "$(dirname "$0")/../.." && pwd)"

# The repo list is repos.toml, read through the telemetry CLI so bash never parses TOML.
# Read it up front: a registry failure must stop the run, not yield an empty loop.
REGISTRY="$(uv run --project "$GUACAMAYO" telemetry --list-repos)"
OWNER="$(uv run --project "$GUACAMAYO" telemetry --repo-owner)"

# fd 3, not stdin: the gh/git calls in the loop body must not be able to eat the list.
while IFS=$'\t' read -r repo dir <&3; do
  if [ ! -d "$dir/.git" ]; then
    echo "=== $repo ==="
    echo "  NOT CLONED: $dir"
    echo
    continue
  fi
  cd "$dir"

  echo "=== $repo ==="

  # Prune stale remote refs
  git remote prune origin 2>/dev/null

  # Find branches that are not main/HEAD/dependabot
  stale=""
  while IFS= read -r ref; do
    branch="${ref#origin/}"
    [ -z "$branch" ] && continue

    # Check if branch's PR was merged
    # A merged PR with this head name is not enough: a branch name can be reused, and
    # the new branch may hold commits that were never merged. Delete only when the
    # remote tip is still the commit that PR merged.
    merged=$(gh pr list --repo "$OWNER/$repo" --state merged --head "$branch" --json number,headRefOid --jq '.[0] | "\(.number) \(.headRefOid)"' 2>/dev/null || true)
    if [ -n "$merged" ]; then
      pr_num="${merged%% *}"
      pr_tip="${merged#* }"
      tip=$(git rev-parse "origin/$branch" 2>/dev/null || true)
      if [ -z "$tip" ] || [ "$tip" != "$pr_tip" ]; then
        echo "  KEEP (merged PR #$pr_num, but the branch has moved since): $branch"
        continue
      fi
      echo "  $VERB (merged PR #$pr_num): $branch"
      if [ "$APPLY" -eq 1 ] && ! git push origin --delete "$branch" 2>&1 | sed 's/^/    /'; then
        echo "    FAILED to delete $branch"
      fi
      continue
    fi

    # Check if branch has unique commits
    count=$(git log "origin/$branch" --not origin/main --oneline --no-merges 2>/dev/null | wc -l | tr -d ' ')
    date=$(git log "origin/$branch" -1 --format='%ci' 2>/dev/null | cut -d' ' -f1)

    if [ "$count" -eq 0 ]; then
      echo "  $VERB (empty): $branch"
      # Same as the merged path above: a refused delete is printed, never swallowed.
      if [ "$APPLY" -eq 1 ] && ! git push origin --delete "$branch" 2>&1 | sed 's/^/    /'; then
        echo "    FAILED to delete $branch"
      fi
    else
      echo "  STALE ($count commits, last $date): $branch"
      stale="$stale $branch"
    fi
  done < <(git branch -r | grep -v 'origin/main' | grep -v 'origin/HEAD' | grep -v dependabot | sed 's|^ *||')

  # Report staged changes
  staged=$(git diff --cached --stat 2>/dev/null)
  if [ -n "$staged" ]; then
    echo "  STAGED:"
    # shellcheck disable=SC2001  # sed prepends to each line; ${var//^/prefix} can't do this
    echo "$staged" | sed 's/^/    /'
  fi

  # Report uncommitted changes
  modified=$(git status --short 2>/dev/null)
  if [ -n "$modified" ]; then
    echo "  UNCOMMITTED:"
    # shellcheck disable=SC2001  # sed prepends to each line; ${var//^/prefix} can't do this
    echo "$modified" | sed 's/^/    /'
  fi

  echo
done 3<<< "$REGISTRY"

if [ "$APPLY" -eq 1 ]; then
  echo "Done."
else
  echo "Preview only: nothing was deleted. Pass --apply to delete the branches listed."
fi
