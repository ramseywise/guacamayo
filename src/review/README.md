# review — deterministic backbone for the review pipeline

Python package + CLI that enforces the structural invariants of the multi-agent review
system. The split (see `.claude/docs/plans/2026-07-27-review-agent-architecture.md`):
**markdown tells agents what to think about; Python enforces that the output is
structurally sound.** LLM judgment lives in the dimension agents; everything checkable
without a model call lives here.

## The three parts

| Part | Where | Role |
|------|-------|------|
| Deterministic backbone | `review/` (this package) | Schemas, validation, dedup, fingerprints, trends, routing signals, report rendering |
| Review agent | `.claude/agents/review.md` | LLM judgment — one generic harness, dispatched once per active dimension. `wander` keeps its own agent (questions, not findings) |
| Checklists | `.claude/skills/` | Per-dimension checklists + `shared` scan rules, composed into the harness at dispatch; not invoked directly |

Orchestration: `review-cli run` is the single entry point — it owns the full pipeline
from signal detection through report rendering. Skills (`/workflow-review`) call
`review-cli run` and present the result; they no longer orchestrate individual
CLI subcommands. Agents preload the global `review-shared` skill via frontmatter.

## Dimensions

The dimension vocabulary mirrors the `review-*` skill family in galactus, which is
canonical (reconciled 2026-08-11, 5 → 11; `performance` added 2026-08-14, → 12).
Conditional dimensions dispatch only when `signals.py` detects the matching signal.

| Dimension | Prefix | Dispatch |
|-----------|--------|----------|
| `correctness` | CR- | always |
| `intent` | IN- | always |
| `architecture` | AR- | always |
| `safety` | SF- | always |
| `testing` | TE- | always |
| `silent-failure` | SI- | always |
| `performance` | PF- | always |
| `wander` | WD- | always (questions, not findings) |
| `runtime` | RT- | `is_agent_code` |
| `safeguards` | SG- | `is_agent_code` |
| `leakage` | LK- | `is_ml_code` |
| `contracts` | CT- | `has_sanyi_contracts` |

**Adding a dimension means one registry row plus its skill.** `DIMENSIONS` in
`schemas/models.py` holds one row per dimension (name, `Reporter`, ID prefix, activating
signal); `signals.py`, `driver.py` and `REPORTER_ID_PREFIX` are derived from it. The other
half is `.claude/skills/review-<dim>/SKILL.md`, whose `prefix:` frontmatter must match the
row, since the harness reads it to tell the agent which IDs to emit and the schema rejects
anything else. `tests/review/test_dimension_registry_agreement.py` checks the two agree.

No new agent file is needed: the generic `review` harness composes with the new
checklist automatically. `_DIMENSION_TO_AGENT_FILE` lists only dimensions that override
that default (currently just `wander`).

**akira and sanyi were absorbed, not retired.** Sanyi's contract taxonomy *is* the
`contracts` dimension; akira's defect scanning split across
`correctness`/`safety`/`architecture`. The `Reporter` enum keeps `AKIRA_SCAN` /
`AKIRA_WANDER` / `SANYI` as `DEPRECATED_REPORTERS` so historical sweep records still
deserialize; the driver never dispatches them.

Renamed in that reconciliation: `structure` → `architecture` (ST- → AR-), and
`agent-quality` (AQ-) split into `runtime` + `safeguards`. Findings persisted under the
old reporter names still deserialize, but their fingerprints differ, so the first sweep
after the rename shows the old findings as resolved and the new ones as newly appearing.

## Package layout

- `driver.py` — **pipeline owner**: `run_review(config, scan_fn)` orchestrates all stages end-to-end; `sdk_scan` is the real Agent SDK implementation; injectable `scan_fn` for testing
- `prompts.py` — what a scan agent is sent: the harness and dimension checklist, the inlined files, the findings JSON schema
- `schemas/models.py` — the `DIMENSIONS` registry and the Pydantic models: `ReviewFinding`, `ReviewReport`, `SweepRecord`, reporter/severity/category enums, ID-prefix validation
- `validation.py` — finding/report validators (evidence-state vs merge-impact consistency, dispatch coverage)
- `signals.py` — regex file-signal detection → which dimensions activate (no LLM call)
- `deduplication.py` — groups findings that make the same claim about the same place; in doubt, keeps both
- `fingerprint.py` — stable finding fingerprints + sweep persistence (`.claude/docs/reviews/`)
- `trends.py` — sweep-over-sweep diff: new / resolved / recurring findings per dimension
- `render.py` — deterministic Markdown report from merged findings
- `commit_verification.py` — plan-step → commit verification (`verify-commits`)
- `sanyi.py` — sanyi violation → merge-impact mapping
- `docs/` — canonical refs (finding-schema, evidence-model, review-dimensions, review-dod, models) — **machine-consumed**, symlinked into `~/.claude/refs/` for the global skills
- `setup.sh` — idempotent symlink setup for those refs

## Pipeline flow

```
files/diff
  → review-cli run                     # single entry point (the deterministic driver)
      ├─ detect-signals                # Stage 1: which dimensions activate (no LLM)
      ├─ run_static_analysis           # Stage 1b: Layer 1 — deterministic lint (read-only)
      │   └─ StaticAnalysisResult      # separate type; never enters all_findings or dedup
      ├─ sdk_scan × N dimensions       # Stage 2: Claude Agent SDK, concurrent, output_format json_schema
      │   └─ validate_finding          # Pydantic gate; one repair round-trip then hard fail
      ├─ find_duplicate_clusters       # Stage 4: merge same-claim duplicates; order-independent
      ├─ fingerprint + save_sweep      # Stage 5: SweepRecord → .claude/docs/reviews/
      ├─ build_trend_report            # Stage 6: diff vs previous sweep
      └─ render_report                 # Stage 7: deterministic Markdown output → stdout
```

**What gets reviewed.** With `--files`, those files. Without it, everything that differs
from the remote's default branch, committed or not, including new files. If there is
nothing to review the run fails; it never approves.

**Exit codes**

| Code | Meaning |
|------|---------|
| 0 | Reviewed; nothing blocking |
| 1 | The review did not complete: a dimension failed, or there was nothing to review |
| 2 | Bad command line |
| 3 | Reviewed, and the verdict is `request_changes` |

**What reviewers can do.** Each dimension gets Read, Grep and Glob, with no shell, and the
reviewed repo's own hooks, settings and MCP servers are not loaded. A query stops at
`--max-budget-usd` or `--timeout`, and the dimension then counts as failed.

**Findings that cite code that isn't there** are listed under "Set Aside" in the report.
They never block, but they do turn an approve into a comment.

### Stage 1b — Static Analysis (Layer 1)

`review/static_analysis.py` implements deterministic lint detection and invocation.
It runs between scope detection and the concurrent LLM dimension scans.

**Non-negotiable rules:**
- **Read-only only.** The linter is invoked in check mode. `--fix`, `--write`,
  `format`, and `--unsafe-fixes` are forbidden in `TOOL_TABLE` and asserted by tests.
- **Never blocks dispatch.** Dimension scans proceed regardless of whether static
  analysis ran, found violations, or failed entirely. `exit_code` and `merge_decision`
  are never set by this stage (OQ2).
- **Excluded from dedup by construction.** `StaticAnalysisResult` is not a
  `ReviewFinding`; it never enters `all_findings` or `find_duplicate_clusters`. It
  travels on `DriverResult.static_analysis` and is rendered in its own section.
- **No-tool fallback.** When no tool is detected, the driver records
  `status="not_detected"` and adds a skipped `Reporter.LINT` dispatch entry.
  When a tool is configured but not installed, `status="tool_unavailable"`.
  Neither case fails the driver.
- **File scoping.** Changed files are filtered to extensions the tool handles and
  passed after `--` so filenames cannot be parsed as flags. When the changed set
  exceeds 200 files, path args are dropped and the tool uses its own config scope
  (`scoped=False` recorded in the result).

Tool detection order (first match wins): ruff → biome → eslint → golangci-lint → flake8.

### Verdict contract

`review/verdict.py` (`derive_merge_decision`) is the **sole implementation** of the
merge-decision rules: blocker → `request_changes`; important/question/suggestion →
`comment`; nits or nothing → `approve`; `dispatch_failed` → `insufficient_context`.
The driver carries the result on `DriverResult.report` (a validated `ReviewReport`);
skills (`/workflow-review` Stage 6, `/sanyi` review step 5) consume it via
`review-cli verdict <findings.json>` — they never re-derive the rules in prose.
Wander findings are excluded at the driver call site (wander emits questions by
construction; counting it would make `approve` structurally unreachable).

Ad-hoc subcommands (still available for standalone use):
```
  review-cli detect-signals            # standalone signal detection
  review-cli validate-finding          # validate a single finding JSON
  review-cli dedup                     # cluster a findings list
  review-cli fingerprint --save        # fingerprint and save sweep
  review-cli trends                    # trend diff between two sweeps
  review-cli render-report             # render Markdown from findings JSON
```

## Usage

```bash
uv run review-cli --help
uv run pytest tests/review -q
uv run ruff check review tests
bash review/setup.sh        # after moving/renaming anything under docs/
```
