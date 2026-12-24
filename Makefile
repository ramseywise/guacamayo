-include ~/.claude/Makefile.common

.PHONY: help lint test install review-lint review-test hygiene hygiene-dry hygiene-apply clean-worktrees gate dead-code demo sample

help:  ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-12s %s\n", $$1, $$2}'

lint:  ## Ruff, plus the lifecycle skills CLAUDE.md names must exist
	@echo "Checking skill references..."; \
	MISSING=0; \
	for skill in meta-wake meta-grow meta-dream genesis; do \
		if [ ! -f ".claude/skills/$$skill/SKILL.md" ]; then \
			echo "  MISSING: .claude/skills/$$skill/SKILL.md"; MISSING=1; \
		fi; \
	done; \
	[ $$MISSING -eq 0 ] && echo "  OK (all lifecycle skills present)"
	uv run ruff check src tests

test:  ## Run the whole test suite
	uv run pytest tests/ -q

hygiene:  ## Preview branch clean-up across all repos. Deletes nothing
	@bash src/tools/hygiene.sh

hygiene-dry: hygiene  ## Same as hygiene (kept for the old name)

hygiene-apply:  ## Delete merged and empty remote branches across all repos
	@bash src/tools/hygiene.sh --apply

install:  ## Install review-cli (editable)
	uv tool install -e .

review-lint:  ## Lint review package
	uv run ruff check src/review tests/review

review-test:  ## Run review package tests
	uv run pytest tests/review/ -v --tb=short

gate:  ## Complexity baseline + Markdown links + types (exit 0 clean, 1 findings, 2 tool failed)
	uv run python src/tools/lint_gate.py
	uv run python src/tools/check_md_links.py
	uv run mypy

demo:  ## Build a sample dashboard from made-up sessions (no API key, no other repo)
	uv run python src/tools/make_demo.py

sample:  ## Rebuild the tracked sample page, docs/dashboard.html, from made-up sessions
	uv run python src/tools/make_demo.py --publish

dead-code:  ## Report possibly unused code (vulture). A report, never a gate
	-uvx vulture src --min-confidence 60

clean-worktrees:  ## Remove leftover agent worktrees and prune stale refs
	@git worktree prune 2>/dev/null || true; \
	LEFTOVER=$$(git worktree list --porcelain 2>/dev/null \
		| grep '^worktree ' \
		| grep -v "^worktree $$(git rev-parse --show-toplevel)$$" \
		| sed 's/^worktree //' \
		|| true); \
	if [ -z "$$LEFTOVER" ]; then \
		echo "No leftover worktrees."; \
	else \
		for wt in $$LEFTOVER; do \
			case "$$wt" in \
				*/.worktrees/*|*/agent-*) \
					echo "Removing: $$wt"; \
					git worktree remove "$$wt" 2>/dev/null \
						|| echo "  Kept $$wt: it has uncommitted or untracked work (remove it by hand)";; \
				*) echo "Kept $$wt: not an agent worktree";; \
			esac; \
		done; \
	fi
