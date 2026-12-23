# Data ownership and classification

Every store the system reads or writes has one owner, a named writer and a
classification. The table below is the prose form of `src/telemetry/datasets.py`.
`tests/telemetry/test_datasets.py` checks that the two list the same paths, and checks
the classifications against git.

## Classifications

| Class | Meaning | Rule |
|-------|---------|------|
| **Public** | Committed to this public repo | Must be tracked. If it is built from non-public data it must name the gate that strips that data. |
| **Private** | Work state and telemetry about the user's own repos | Must be git-ignored and untracked. |
| **Sensitive** | Transcripts, identity files, reflections | Must be git-ignored and untracked, and is never summarised into a public file. |

Derived data takes the classification of its most restricted source unless a gate removes
that source's content.

## Datasets

| Path | Owner | Writer | Class |
|------|-------|--------|-------|
| `~/.claude/projects` | Claude Code | Claude Code | Sensitive |
| `~/workspace/librarian/data/raw/sessions` | librarian | librarian session sync | Sensitive |
| `~/workspace/librarian/data/sessions.db` | librarian | `telemetry --facts` | Private |
| `.sounding/sounding.md` | guacamayo | `/meta-dream` | Sensitive |
| `.sounding/user.md` | guacamayo | `/meta-dream` | Sensitive |
| `.sounding/portfolio.md` | guacamayo | `/meta-dream` | Sensitive |
| `.sounding/growth` | guacamayo | `/meta-grow` appends, `/meta-dream` clears | Sensitive |
| `.sounding/reflections` | guacamayo | `/meta-dream` | Sensitive |
| `.sounding/notes` | guacamayo | `/meta-grow`, `/meta-dream` | Private |
| `.sounding/telemetry` | guacamayo | telemetry CLI, hooks, `telemetry-cron.sh`, `/meta-wake`, `/meta-feedback` | Private |
| `.sounding/insights` | guacamayo | `/meta-insights`, `/meta-retro` | Private |
| `.sounding/tooling-ledger.md` | guacamayo | `/track`, `/meta-retro` | Private |
| `.sounding/eval-results.jsonl` | guacamayo | `scripts/eval-runner.sh` | Private |
| `.sounding/sweeps` | guacamayo | `telemetry --sweep` | Private |
| `.claude/docs/review-findings.jsonl` | guacamayo | `review-cli` | Private |
| `.claude/docs/plans` | guacamayo | workflow skills | Private |
| `logs` | guacamayo | launchd jobs | Private |
| `repos.toml` | guacamayo | hand-edited | Public |
| `.sounding/queue.md` | guacamayo | `/meta-dream` | Public |
| `.sounding/refs` | guacamayo | `/meta-dream` | Public |
| `docs/dashboard.html` | guacamayo | `telemetry --facts` | Public, gated |

## Ownership rules

- **librarian owns the sessions store and the transcript archive.** guacamayo writes
  session rows into that store and owns everything computed from it. The cross-repo read
  is permanent: the dashboard does not work if librarian is not cloned.
- **`/meta-dream` is the only writer of the three seeds.** Other skills append to the
  accumulator or overwrite the handover.
- **`repos.toml` is the only list of governed repos.** A repo's `visibility` there is what
  the publish gate reads.
- **The metacognition loop never writes hooks or settings.** It writes proposals.

## The publish gate

`telemetry.repos.publishable(rows)` drops rows whose `repo` is registered as private. A
tracked file may hold data about a private repo only after a gate has removed it.

### Where it is applied

| Rendered content | Gate |
|------------------|------|
| Review findings | `publishable()` in `__main__.py` |
| Repo effort table (cost and commits per repo) | `_private_repos()` in `dashboard.py` |
| Decision log (rows that target a repo) | `_private_repos()` in `dashboard.py` |

Workspace totals (commits, lines, PRs summed over all repos) include private repos. They
name no repo. `test_tracked_dashboard_has_no_private_repo_rows` reads the committed page
and fails if a private repo's row appears in it.

Versions of `docs/dashboard.html` committed before 2026-12-23 contain a private repo's
cost and commit figures. They remain in git history.
