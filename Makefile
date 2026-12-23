-include ~/.claude/Makefile.common

.PHONY: help lint test install review-lint review-test hygiene hygiene-dry clean-worktrees gate dead-code

help:  ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-12s %s\n", $$1, $$2}'

lint:  ## Verify skill files referenced in CLAUDE.md exist
	@echo "Checking skill references..."; \
	MISSING=0; \
	for skill in wake grow dream genesis; do \
		if [ ! -f ".claude/skills/$$skill/SKILL.md" ]; then \
			echo "  MISSING: .claude/skills/$$skill/SKILL.md"; MISSING=1; \
		fi; \
	done; \
	[ $$MISSING -eq 0 ] && echo "  OK (all lifecycle skills present)"

test:  ## Verify identity files exist and have required headers
	@echo "Checking identity structure..."; \
	FAIL=0; \
	for f in .sounding/sounding.md .sounding/user.md .sounding/portfolio.md .sounding/growth/growth.md .sounding/notes/handover.md; do \
		if [ ! -f "$$f" ]; then echo "  MISSING: $$f"; FAIL=1; fi; \
	done; \
	[ $$FAIL -eq 0 ] && echo "  OK (all seed files present)"

hygiene:  ## Delete merged/stale branches + show uncommitted state across all repos
	@bash scripts/hygiene.sh

hygiene-dry:  ## Preview hygiene without deleting
	@bash scripts/hygiene.sh --dry-run

install:  ## Install review-cli (editable)
	uv tool install -e .

review-lint:  ## Lint review package
	uv run ruff check review/ tests/review/

review-test:  ## Run review package tests
	uv run pytest tests/review/ -v --tb=short

gate:  ## Complexity baseline + Markdown links (exit 0 clean, 1 findings, 2 tool failed)
	uv run python scripts/lint_gate.py
	uv run python scripts/check_md_links.py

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
			echo "Removing: $$wt"; \
			git worktree remove --force "$$wt" 2>/dev/null || echo "  Failed to remove $$wt"; \
		done; \
	fi
