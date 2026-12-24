# Reviewer eval

Does the 12-dimension reviewer find planted defects, what does it cost, and is it better than one
general prompt? 39 small cases: 28 with one planted defect, 11 clean. The first 30 were written on
2026-12-17 before any run; 9 were added on 2026-12-24 before the run reported below.

## Results (2026-12-24, haiku, 3 runs of each arm)

PROSE_PLACEHOLDER

<!-- results:start (written by `review.evals report --write-readme`) -->
<!-- results:end -->

How to read the tables:

- "Caught" counts a planted defect as found when a finding names the right file and lines in words the label
  expects. "Flagged" means at least one blocker or important finding on a clean case; "false alarms" counts
  those findings.
- "N runs combined" is what the runs find together, at N times the cost. The per-run row is the fair one.
- "Unmatched" is blocker or important findings on a defect case that match no label. Some are real problems
  the case did not plant; nobody has sorted them.
- `+judge` rows are the same panel findings after a judge dropped the ones it scored under 0.3.

## First run (2026-12-17, haiku)

All 30 cases, one run each:

| Arm | Defects caught | Clean cases flagged | False alarms on clean cases | Findings per case | Cost per case | Time per case |
|---|---|---|---|---|---|---|
| Panel (8–11 dimensions per case) | 21/22 | 7/8 | 60 | 15.8 | $0.146 | 45s |
| Single prompt | 22/22 | 7/8 | 10 | 1.7 | $0.015 | 18s |

"Flagged" means at least one blocker or important finding on a clean case; "false alarms" counts those findings.

The single prompt was run before the latest reviewer changes, the panel after them, so treat small
differences as noise. Panel rows are in `results-panel-all-cases.jsonl` (which also holds a second run of two
cases); single-prompt rows are in `results.jsonl`.

What this says so far:

- **The panel has not beaten the single prompt.** It catches no more defects, costs about 9 times as much and
  raises 6 times as many false alarms. These cases are small and have one defect each, so they may be too easy
  to separate the two.
- **The panel's one miss is a scoring miss.** On `latest-run-by-file-order`, `correctness` reported the defect as a
  blocker on the right line, in words the label's keywords do not cover. The label was left alone rather than
  loosened after seeing the result.
- **False alarms are the weak point**, mostly from `testing` and `safety`.
- `wander` asks questions rather than reporting defects, so this eval cannot score it.
- Two dimension calls failed (malformed output; a message over the SDK's size limit). The cost of a call that
  dies without a result is not recorded, so panel cost is slightly low.

One run per case is a small sample. Do not cut a dimension on this alone.

## Deduplication fix

Deduplication used to merge findings that were merely close together, and could discard a real blocker. It now
merges only findings that make the same claim. On the 10 cases run each time (7 defects, 3 clean):

| Panel run | Defects caught | False alarms on clean cases | Findings per case |
|---|---|---|---|
| Old deduplication (`results.jsonl`) | 7/7 | 16 | 4.8 |
| Old deduplication, later run (not kept here) | 5/7 | 14 | 4.4 |
| New deduplication | 7/7 | 36 | 18.5 |

Both misses in the middle row were found by a reviewer and then merged away. What was caught depended on the
order findings arrived in, so the 7/7 in the first row was partly luck.

The extra false alarms were always raised; the old merging hid them along with real defects. Reducing them is
work for the reviewer prompts. Some true duplicates also remain, and a few different claims with similar titles
still merge. The report lists the title of everything merged away.

## Cost reduction

Same cases before and after:

| Arm | Cases | Before | After |
|---|---|---|---|
| Panel | 10 | $0.684, 106s | $0.172, 50s |
| Single prompt | 22 | $0.077, 57s | $0.016, 19s |

The earlier runs are in `results-thinking-on.jsonl`. What changed, in `query_findings`:

- Thinking is off. In single-case probes this was the largest saving.
- Small files are put in the prompt, so the model does not spend turns reading them.
- Runs are isolated: no CLAUDE.md, hooks, plugins or MCP servers.
- Tools are Read, Grep and Glob only. Isolation drops the user's Bash guards, so Bash is not offered.

Detection did not drop on the shared cases. The panel's false alarms went from 13 to 16, within what one run
can show. Both counts used the old deduplication.

## Judge on the panel's findings (2026-12-24, #182)

Question: does dropping the findings a judge does not believe cut the false alarms without losing catches? The
judge (`src/telemetry/judge.py`, Haiku through the `claude` CLI) was asked of each blocker or important finding
in the stored panel run: does the code shown contain this defect? A finding under 0.7 was dropped. No reviewer was
rerun; the input is `results-panel-all-cases.jsonl` and the output is `results-panel-judged.jsonl`.

| Arm | Defects caught | Clean cases flagged | False alarms on clean cases | Blocker/important findings kept |
|---|---|---|---|---|
| Panel | 21/22 | 7/8 | 60 (80 with the repeated case) | 341 |
| Panel + judge | 18/22 | 0/8 | 0 | 59 |

- **At 0.7 the false alarms went to zero, and real catches went with them**: `agent-loop-unbounded` (both runs),
  `cron-always-exit-zero` and `n-plus-one-authors`. 0.7 is the threshold the retro judge uses; it is too strict here.
- **Between 0.25 and 0.30 the judge keeps every catch and removes every false alarm** (sweep below). The
  probabilities do separate the two groups: no finding on a clean case scored 0.25 or more, and every planted
  defect has a matching finding above 0.30.
- **That threshold was picked on the data it is scored on**, with 9 clean runs and a gap of one step. Treat it as
  a hypothesis: it needs a fresh panel run, judged at 0.3 fixed in advance, before the judge filters real reviews.

Threshold sweep over the stored probabilities, all 32 runs (the two repeated cases count twice, so 23 defect runs
and 9 clean runs), no new calls:

| Threshold | Defects caught | Clean cases flagged | False alarms | Findings kept |
|---|---|---|---|---|
| 0.00 (no judge) | 22/23 | 8/9 | 80 | 341 |
| 0.10 | 22/23 | 6/9 | 19 | 186 |
| 0.20 | 22/23 | 4/9 | 4 | 130 |
| 0.25 | 22/23 | 0/9 | 0 | 115 |
| 0.30 | 22/23 | 0/9 | 0 | 105 |
| 0.35 | 21/23 | 0/9 | 0 | 97 |
| 0.50 | 20/23 | 0/9 | 0 | 82 |
| 0.70 | 18/23 | 0/9 | 0 | 59 |

The one miss at every threshold is the scoring miss on `latest-run-by-file-order` described above.

- All 341 findings got an answer. The judge ran on the Claude plan, so its cost is not in the table; it took about
  680 short calls and added roughly 80 seconds per case at 6 workers.
- One run, one judge model. Jev and the OpenAI Decisions API were not compared: there is no key for either.

## Running it

```sh
uv run python -m review.evals run --arm baseline --max-usd 0.5
uv run python -m review.evals run --arm panel --case cron-exit-clean --max-usd 0.5
uv run python -m review.evals report        # no model calls
uv run python -m review.evals judge --results evals/review/results-panel-all-cases.jsonl --out evals/review/results-panel-judged.jsonl
uv run python -m review.evals report --results evals/review/results-panel-all-cases.jsonl --with evals/review/results-panel-judged.jsonl
uv run python -m review.evals sweep --results evals/review/results-panel-all-cases.jsonl --judged evals/review/results-panel-judged.jsonl
```

`--max-usd` defaults to $1. It stops new cases from starting, so a run can go over by the cases already in
progress. Results are appended to `results.jsonl`, and finished cases are skipped on the next run. After changing a
prompt or setting, move `results.jsonl` aside first or the old scores are reused.
