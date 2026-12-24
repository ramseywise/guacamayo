# Data ownership and classification

Every store the system reads or writes has one owner, a named writer and a
classification. The table below is the prose form of `src/telemetry/datasets.py`.
`tests/telemetry/test_datasets.py` checks that the two list the same paths, and checks
the classifications against git.

## Classifications

| Class | Meaning | Rule |
|-------|---------|------|
| **Public** | Committed to this public repo | Must be tracked. If it is built from non-public data it must say, per source, what it takes from it. |
| **Private** | Work state and telemetry about the user's own repos | Must be git-ignored and untracked. |
| **Sensitive** | Transcripts, identity files, reflections | Must be git-ignored and untracked. A public file may take a count or a measure from it, never its text. |

Derived data takes the classification of its most restricted source, unless it takes
only what the "what the page takes" table below allows.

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
| `.sounding/eval-results.jsonl` | guacamayo | `src/tools/jobs/eval-runner.sh` | Private |
| `.sounding/sweeps` | guacamayo | `telemetry --sweep` | Private |
| `.claude/docs/review-findings.jsonl` | guacamayo | `review-cli` | Private |
| `.claude/docs/plans` | guacamayo | workflow skills | Private |
| `logs` | guacamayo | launchd jobs | Private |
| `repos.toml` | guacamayo | hand-edited | Public |
| `.sounding/queue.md` | guacamayo | `/meta-dream` | Public |
| `.sounding/refs` | guacamayo | `/meta-dream` | Public |
| `docs/dashboard.html` | guacamayo | `make sample` | Public, built from made-up sessions |
| `data/dashboard.html` | guacamayo | `telemetry --facts` | Private, built from the sources below |

## Ownership rules

- **librarian owns the sessions store and the transcript archive.** guacamayo writes
  session rows into that store and owns everything computed from it. The cross-repo read
  is permanent: the dashboard does not work if librarian is not cloned.
- **`/meta-dream` is the only writer of the three seeds.** Other skills append to the
  accumulator or overwrite the handover.
- **`repos.toml` is the only list of governed repos.** A repo's `visibility` there is what
  the publish gate reads.
- **The metacognition loop never writes hooks or settings.** It writes proposals.

## What the page takes

No tracked file is built from non-public data. `docs/dashboard.html` is the page layout
filled with numbers from made-up sessions (`make sample`). The page built from the real
store is `data/dashboard.html`, which is git-ignored; `telemetry --facts` makes it from the
layout and never writes the tracked file.

The local page is still the one that gets shown to other people, so it declares what it
takes from each source. The table is the prose form of the dashboard's `sources` in
`src/telemetry/datasets.py`; a test checks that the two agree.

| Source | Takes | What is shown |
|--------|-------|---------------|
| `~/workspace/librarian/data/sessions.db` | **measures** | Sums, rates and distributions over sessions, findings, verdicts and git activity. Names of tools, skills, models, agents and repos. No prompt, reply, command, file path or finding title. |
| `.sounding/telemetry` | **text** | Loop decisions from `actions.jsonl` with their reason text, and scope decisions. From the hook logs only hook names and counts. From the feedback log only the date of the last run. |
| `.sounding/tooling-ledger.md` | **text** | Experiment names, metrics and statuses as written in the ledger. |
| `.sounding/insights` | **count** | The date of the newest insights run. |
| `.sounding/reflections` | **count** | How many reflection files exist. |
| `logs` | **count** | When the scheduled jobs last ran. |

- **count**: how many files or rows, or the newest date. No text.
- **measures**: numbers computed over rows, with names of tools, skills, hooks, models and
  repos. No free text. A skill name comes from a slash command typed in a session, so a
  made-up command name would be shown.
- **text**: text from the source is shown as it was written.

Nothing else is a source. The page reads no identity seed, no growth entry, no handover,
no plan doc and no reflection text. Transcripts reach it only through the store, as
measures.

### How this is checked

`tests/telemetry/test_publication_boundary.py` writes a marker string into every
non-public dataset in the repo and into every free-text field of a transcript, builds a
page with the real pipeline, and searches the page. A marker from a **count** or
**measures** source must be absent. A marker that is present must come from a source
declared **text**, and every source declared **text** must show one. A new non-public
dataset fails the test until it gets a marker.

### What is not checked

- **Text sources are published as written.** No code reads `actions.jsonl` reasons or
  ledger rows for personal detail. Keeping it out is a convention for whoever writes
  them: the loops, `/meta-wake` (which records the reason given for accepting or
  rejecting a proposal) and `/track`.
- **Retired regions keep their old text.** Regions retired from injection are hidden on
  the page but still hold what they held when they were retired, including finding
  titles and experiment histories. The pipeline no longer writes to them.
- **The Overview would embed an insights report** found at `docs/insights/insights-report.html`.
  `/meta-insights` writes its report to `.sounding/insights/`, so nothing is embedded
  today and the page shows no card for it. Moving the report into `docs/` would publish model-written text about sessions.

## The repo gate

`telemetry.dashboard.sources._private_repos()` lists the repos registered private in
`repos.toml`, and `telemetry.repos.publishable(rows)` drops rows about them. The gate
does one thing: it keeps a private repo off the page. It does not look for personal text.

### Where it is applied

| Rendered content | Gate |
|------------------|------|
| Review findings | `publishable()` in `__main__.py` |
| Repo effort table (cost and commits per repo) | `_private_repos()` in `dashboard/` |
| Decision log (rows that target a repo) | `_private_repos()` in `dashboard/` |

Workspace totals (commits, lines, PRs summed over all repos) include private repos. They
name no repo. `test_tracked_dashboard_does_not_name_a_private_repo` reads the committed
page and fails if a private repo's name appears anywhere in it, and
`test_tracked_dashboard_is_the_sample_page` fails if it is not the sample.

Versions of `docs/dashboard.html` committed before 2026-12-24 were built from real
sessions, and those before 2026-12-23 contain a private repo's cost and commit figures.
They remain in git history.
