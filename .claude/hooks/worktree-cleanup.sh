#!/usr/bin/env bash
# worktree-cleanup.sh — Stop/SubagentStop hook
# Prunes stale worktree refs and removes leftover worktree directories.
# Runs after agent completion to prevent pre-commit SKIP noise from orphaned worktrees.
#
# Bypass: SKIP_WORKTREE_CLEANUP=1

set -euo pipefail

[ "${SKIP_WORKTREE_CLEANUP:-0}" = "1" ] && exit 0

repo_root=$(git rev-parse --show-toplevel 2>/dev/null) || exit 0

cd "$repo_root"

git worktree prune 2>/dev/null || true

# Check for remaining non-main worktrees that look like agent leftovers
leftover=$(git worktree list --porcelain 2>/dev/null \
  | grep '^worktree ' \
  | grep -v "^worktree $repo_root$" \
  | sed 's/^worktree //' \
  || true)

[ -z "$leftover" ] && exit 0

removed=0
kept=0
recent=0
for wt in $leftover; do
  case "$wt" in
    */.worktrees/*|*/agent-*)
      # Never --force. A worktree holding uncommitted work is live work, not
      # residue — an agent that is still running looks identical to one that
      # died. Removing it destroys the diff with no recovery path (GUA-116:
      # three in-flight agent worktrees were force-removed mid-run).
      if [ -n "$(git -C "$wt" status --porcelain 2>/dev/null)" ]; then
        echo "Kept worktree with uncommitted changes: $wt"
        kept=$((kept + 1))
        continue
      fi
      # A clean worktree is not proof its agent is done: one that has only read so
      # far, or has committed everything, is clean too. SubagentStop fires for every
      # agent, so leave anything touched in the last ${WORKTREE_MIN_AGE_MINS:-120}
      # minutes to its owner.
      # WORKTREE_MIN_AGE_MINS=0 turns the age check off.
      if [ "${WORKTREE_MIN_AGE_MINS:-120}" -gt 0 ] \
        && [ -n "$(find "$wt" -maxdepth 2 -mmin -"${WORKTREE_MIN_AGE_MINS:-120}" 2>/dev/null | head -1)" ]; then
        echo "Kept recent worktree (may belong to a running agent): $wt"
        recent=$((recent + 1))
        continue
      fi
      if git worktree remove "$wt" 2>/dev/null; then
        removed=$((removed + 1))
      fi
      ;;
  esac
done

if [ "$removed" -gt 0 ]; then
  echo "Cleaned up $removed leftover worktree(s)."
fi
if [ "$kept" -gt 0 ]; then
  echo "Left $kept worktree(s) in place — uncommitted work."
fi

if [ "$recent" -gt 0 ]; then
  echo "Left $recent recent worktree(s) in place — remove with: make clean-worktrees"
fi

exit 0
