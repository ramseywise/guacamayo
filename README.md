# Guacamayo

Guacamayo measures how Claude Code sessions actually ran, reviews code along twelve
dimensions, and turns what it finds into proposed changes to its own hooks, skills and
rules. A person approves every change.

## The problem

AI-assisted development leaves no record of how it went. A session costs tokens, hits
errors, repeats the same workaround and ends; the next one starts with the same tooling.
Guacamayo keeps the record, computes the numbers from it, and treats each change to the
tooling as an experiment with a metric and a due date.

## Try it

```console
$ git clone https://github.com/ramseywise/guacamayo && cd guacamayo
$ make demo
demo: 66 made-up sessions
demo: 36 regions emptied
demo: open data/demo/docs/dashboard.html
```

Needs [uv](https://docs.astral.sh/uv/) and nothing else: no API key, no other repo, no
session history. It writes made-up transcripts for three invented repos and runs the
same pipeline the daily job runs. Every number on that page is sample data. The tracked
[docs/dashboard.html](docs/dashboard.html) is the same sample page, rebuilt by `make sample`.

### Check a clone

```console
$ uv sync --group dev
$ make test      # the whole suite
$ make lint      # ruff, plus the lifecycle skills CLAUDE.md names
$ make gate      # complexity baseline and Markdown links
```

### Run it on your own sessions

1. Clone librarian to `~/workspace/librarian`. It owns the sessions store
   (see [docs/architecture/ownership.md](docs/architecture/ownership.md)).
2. List the repos to cover in `repos.toml`. A repo marked `visibility = "private"` is
   kept off the dashboard.
3. `uv run telemetry --facts`, then open `data/dashboard.html`. That page is git-ignored:
   your own numbers never go into the tracked sample page.
4. On macOS, `src/tools/jobs/install-jobs.sh` installs the five scheduled jobs for this clone.
   `--no-load` writes the job files without starting them.
   - `com.wiseer.guacamayo.telemetry`: daily 09:00, ingests transcripts (`telemetry --facts`),
     then the insights spawn and ledger graduation.
   - `com.wiseer.guacamayo.retro`: daily 09:30, feedback on new insights, then a propose-only
     retro when none is newer than 7 days.
   - `com.wiseer.guacamayo.board`: every 10 minutes, GitHub state into `board.json`.
   - `com.wiseer.guacamayo.sweep`: Mondays 08:00, the portfolio sweep (`telemetry --sweep`).
   - `com.wiseer.eval-runner`: Mondays 10:00, the review eval (`eval-runner.sh`).

Read [what the page takes](docs/architecture/ownership.md#what-the-page-takes) before
showing a page built from your own sessions to anyone else.

The lifecycle skills (`/meta-wake`, `/meta-grow`, `/meta-dream`) and how the identity was
formed are described in [docs/system.md](docs/system.md). This repo is one live instance;
it is not a template to install.

## How it works

```
Capture      Claude Code transcripts, GitHub state, git, hook logs
Store        one row per session in SQLite
Observe      signals, each with the row count it was computed from
Understand   friction patterns and recurrence (/meta-insights)
Improve      proposals, experiments, decisions (/meta-feedback, /meta-retro, /track)
Show         data/dashboard.html, board.json, weekly sweep digests
```

Three parts, in one repo:

| Part | Where | What it is |
|---|---|---|
| **Telemetry** | `src/telemetry/` | Python. Turns transcripts and GitHub state into every number on the dashboard. [README](src/telemetry/README.md) |
| **Review** | `src/review/` | Python decides which dimensions run and merges the findings; an LLM agent per dimension decides what is wrong. [README](src/review/README.md) |
| **Identity and loop** | `.claude/skills/`, `.sounding/` | Markdown skills that carry context across sessions and run the insights → feedback → retro loop. [docs/system.md](docs/system.md) |

The canonical description is [docs/architecture/overview.md](docs/architecture/overview.md),
with [who owns each store](docs/architecture/ownership.md) and
[the rules and what enforces each one](docs/architecture/invariants.md).

## What it does today

- **Review.** Eight dimensions always run and four are added by what the files are, so a
  leakage scan never runs on a docs change. Findings are scoped to the diff
  (`introduced`, `adjacent`, `pre_existing`).
- **Dashboard.** Seven tabs, rebuilt daily. A tile that cannot be computed says so; it
  does not show zero.
- **Loop liveness.** Each scheduled job counts as done only if its output changed.
  Failures are recorded and shown on the Loop Health tab. This check exists because the
  jobs once failed for weeks while logging `exited 0`.
- **Privacy boundary.** The repo is public and the data is not. A test plants a marker in
  every private file and in every free-text field of a transcript, builds a page, and
  fails if a marker reaches it. See [what the page takes](docs/architecture/ownership.md#what-the-page-takes).

## Commands

| Question | Command | Needs |
|---|---|---|
| What does the dashboard look like? | `make demo`, or open `docs/dashboard.html` | Nothing |
| Which review dimensions apply to these files? | `uv run review-cli detect-signals <files>` | Nothing |
| Review a change before committing it | `uv run review-cli run --repo .` | A Claude Code login |
| Where did the tokens go, and are sessions healthy? | `uv run telemetry --facts`, then open `data/dashboard.html` | The sessions store in a [librarian](docs/architecture/ownership.md) clone |
| What state is every issue and pull request in? | `uv run telemetry --board` | `gh`, signed in |
| Do the plans and the issues agree? | `uv run telemetry --consistency` | `gh`, signed in |
| Is the insights and retro loop running? | `uv run telemetry --loop-status` | Nothing |
| Which experiments are about to close on their own, as a pass or a failure? | `uv run telemetry --graduate --dry-run` | The sessions store |
| Do the experiments marked verified still hold? | `uv run telemetry --recheck` | The sessions store |
| Did a closed experiment's change cause the drop, and did it last? | `uv run telemetry --loop-evidence`, then read [docs/loop-evidence.md](docs/loop-evidence.md) | Nothing |
| What exactly does each signal count? | [docs/signals.md](docs/signals.md) (`uv run telemetry --signal-docs` rewrites it) | Nothing |
| Does the evidence in each retro proposal support it? | `uv run telemetry --judge-proposals --dry-run` | A Claude Code login |
| What changed across all my repos this week? | `uv run telemetry --sweep` | `gh` and a Claude Code login |
| Does it all still work? | `make test` | Nothing |
| Is the code getting worse? | `make gate` | Nothing |

The scheduled jobs are launchd templates in `src/tools/jobs/`. `src/tools/jobs/install-jobs.sh` fills in
the paths for a clone and loads them (macOS only).

## The Dashboard

| Tab | Question |
|-----|----------|
| **Overview** | Where did the work go, which skills ran, and what is waiting? Then how guacamayo works. |
| **Cost & Efficiency** | Where did the tokens go, and what did that effort buy? |
| **Session Health** | How did sessions run, and what pushed back? |
| **Context Health** | Is context under control? |
| **Loop Health** | Did each stage of the loop actually fire? |
| **Experiments** | Do retro recommendations become changes that get settled? |
| **Retro** | Which retro rounds were applied, and what happened to each proposal? |

## Checks

`make gate` runs both, and CI runs them on every pull request.

| Check | Command | Fails when |
|---|---|---|
| Complexity baseline | `uv run python src/tools/lint_gate.py` | A function not in `lint-baseline.json` is too complex, too long, has an unused argument or holds commented-out code; a baseline entry no longer matches; a `# noqa` or `# type: ignore` has no rule code or no reason |
| Markdown links | `uv run python src/tools/check_md_links.py` | A link in a tracked `.md` file points at a file the repo does not track |

Both exit `0` when clean, `1` on findings and `2` when the check itself could not run.
The baseline only shrinks: fix a function, run `uv run python src/tools/lint_gate.py --prune`
and commit the result. `make dead-code` prints vulture's list of possibly unused code; it
is a report and never fails a build.

## Limits

- **It measures one developer on one machine.** It reads Claude Code transcripts only.
- **The real dashboard needs a second repo.** The sessions store lives in a librarian
  clone. `make demo` is the path that works without it.
- **The tracked dashboard is sample data.** The page built from real sessions is local
  (`data/dashboard.html`) and is not published.
- **It does not measure whether a session achieved its task.** It measures what the
  session cost and whether the pipeline ran. An approved change is judged on the one
  metric named in its ledger row.
- **The loop is not yet shown to improve anything.** A closed experiment shows a metric
  crossed its target after a change, not that the change caused it.
  [docs/loop-evidence.md](docs/loop-evidence.md) holds the before, after, comparison, net-change and
  recheck readings for each closed experiment, and says what one developer's sessions
  cannot show. No experiment has closed on its own yet, so the table is empty (#194).
- **Skill evals check routing, not judgment.** `src/tools/jobs/eval-runner.sh` checks that an
  input would reach a skill. A bad rule is caught by human review and undone by hand.
- **The store is a projection, not a log.** A changed parser rewrites history; the
  previous value is not kept.
- **Text in two files is published as written.** Decision reasons and experiment names
  go onto the public page unchecked. Keeping personal detail out of them is a convention.
- **Open issues**: `insights-log.md` has no compaction (#142); a proposal that recurs and
  is never acted on is not tracked (#143); few experiments link to the friction pattern
  they came from (#145).

## Origin

Guacamayo (macaw) is a fork of the **Puffin** framework for agent identity and
continuity, originally created and shared by T. The identity that emerged here is
**Sounding** (2026-07-13). That side of the repo is described in
[docs/system.md](docs/system.md). MIT licence.
