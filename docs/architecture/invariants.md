# Invariants

The rules the system depends on, and what enforces each one. A rule with no test, hook or
permission behind it is listed as **convention**: it holds only while people and skills
follow it.

## Data

| # | Invariant | Enforced by |
|---|-----------|-------------|
| D1 | The sessions store holds one row per session. Re-ingesting replaces the row and never duplicates it. | `tests/telemetry/test_factstore.py::test_upsert_is_idempotent_on_session_id`, `::test_upsert_replaces_rather_than_duplicates` |
| D2 | Columns shared by both data eras are never null. | `test_factstore.py::test_schema_rejects_null_cross_era_column` |
| D3 | A metric whose column is null for an era is never computed across that era. | `tests/telemetry/test_dashboard.py` (July-only fence tests) |
| D4 | A signal is in exactly one state: registered, needs-collection or unobservable. The last two state a reason. | `tests/telemetry/test_signals.py::test_states_are_mutually_exclusive`, `::test_unobservable_entries_name_a_reason`, `::test_needs_collection_entries_name_their_remedy` |
| D4a | Every registered signal has a definition and a calculation version, and `docs/signals.md` is what the registry renders. A streak or trend does not run across a version change. | `tests/telemetry/test_signal_definitions.py` |
| D5 | The dashboard is not rendered from a stale or empty store. | `tests/telemetry/test_store_guard.py` |
| D6 | Default paths resolve inside this repo, whatever the working directory. | `tests/telemetry/test_default_paths.py` |
| D7 | Every line in `actions.jsonl` is valid JSON, including rows written by the cron script. | `tests/telemetry/test_spawn_failures.sh` (run by `test_cron_spawns.py`), `tests/telemetry/test_actions.py` |
| D8 | Counts and links stated in docs match the code. | `tests/test_docs_consistency.py` |

## Privacy

| # | Invariant | Enforced by |
|---|-----------|-------------|
| P1 | Private and sensitive datasets are git-ignored and have no tracked files. | `tests/telemetry/test_datasets.py::test_non_public_dataset_is_ignored_and_untracked` |
| P2 | A tracked file built from non-public data says, per source, what it takes: a count, measures or text. No sensitive source is declared as text. | `test_datasets.py::test_public_dataset_declares_what_it_takes_from_each_source`, `test_publication_boundary.py::test_no_sensitive_dataset_is_declared_as_text` |
| P3 | Rows about a private repo do not reach a tracked file. | `tests/telemetry/test_repos.py::test_publishable_drops_private_repos_only`, the three privacy tests in `tests/telemetry/test_repo_economics.py`, and `test_datasets.py::test_tracked_dashboard_does_not_name_a_private_repo` on the committed page. A new per-repo renderer is not covered until it gets its own test. |
| P5 | Text from transcripts, identity files, reflections, growth entries, handover notes, plan docs, logs and hook-log context does not reach the page. Only sources declared as text show text. | `tests/telemetry/test_publication_boundary.py`: planted markers, real pipeline, sandbox page. |
| P6 | Text from a source declared as text (`actions.jsonl` reasons, ledger rows) holds no personal detail. | **Convention.** Nothing reads that text before it is published. |
| P4 | The portfolio sweep reviews in a throwaway worktree, removes it, and leaves the user's clone with no extra worktree. | `tests/telemetry/test_sweep.py` |

## Control

| # | Invariant | Enforced by |
|---|-----------|-------------|
| C1 | Claude does not commit or push. | Permission deny rules in settings |
| C2 | The metacognition loop proposes changes to hooks, skills and settings. It does not apply them. | **Convention**, plus the settings deny rules for commits. The unattended retro writes one report file and nothing else. |
| C3 | Only proposals marked `auto_eligible`, for a known action, are ever dispatched unattended. `--act` defaults off. | `test_only_auto_eligible_proposals_dispatched` and the unknown-action test after it, in `tests/telemetry/test_actions.py`. The `--act` default itself is **convention** (argparse default, no test). |
| C4 | `/meta-dream` is the only writer of the identity seeds, and writes a ledger row before clearing the accumulator. | `.claude/hooks/dream-ledger-gate.sh` gates the clear. Sole-writer is **convention**. |
| C5 | A scheduled job is recorded as done only if it exited 0 and its output changed. A failed job leaves no stamp and can run again the same day. | `tests/telemetry/test_spawn_failures.sh`, `test_insights_spawn.sh`, `test_retro_spawn.sh` |
| C6 | A review finding whose ID prefix does not match its dimension is rejected. | `tests/review/test_dimensions.py` |
| C7 | `review-cli resolve-capability` exits 1 when a capability's agent did not load. | `tests/review/test_capabilities.py`. That `/fog` then reports the hole instead of running the advisor inline is **convention** (skill text). |

## Changing an invariant

Change the test or hook in the same commit as the rule. If a rule moves from convention to
enforced, replace **convention** with the name of what enforces it.
