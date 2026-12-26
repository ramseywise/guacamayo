# Reviewer eval

Does the 12-dimension reviewer find planted defects, what does it cost, and is it better than one
general prompt? 39 small cases: 28 with one planted defect, 11 clean. The first 30 were written on
2026-12-17 before any run; 9 were added on 2026-12-24 before the run reported below.

Eight large cases were added on 2026-12-24 after that run (batch `2026-12-24-large`): four small projects of 13 or 14 files and 600 to 700 lines, each with four planted
defects in different files, and a clean twin of each with the four fixed. The defects are taken from real
bugs in this repo; each case's `origin` names them. Labels and keywords were written before any run and
were not changed afterwards. They have had one run of each arm, reported under "Large cases" below and kept
in its own results file. Every other figure here is for the 39 small cases, and the generated table lists the
four large defect cases as "not run" because it covers the three-run results only.

Twelve more small cases were added on 2026-12-24 (batch `2026-12-24-kinds`, #189) and **have not been run**:
six defects and a clean twin of each, of kinds the set lacked. The generated table lists the six as "not run".

| Kind | Defect case | Clean twin |
|---|---|---|
| Security-sensitive | `signed-link-expiry-unsigned`, `reset-token-reusable` | `signed-link-clean`, `reset-token-clean` |
| A regression the existing tests pass | `rounding-half-even-regression`, `batch-writer-drops-tail` | `rounding-clean`, `batch-writer-clean` |
| The tempting fix is wrong | `signup-email-race`, `charge-retry-double-charge` | `signup-unique-clean`, `charge-retry-clean` |

Each fixture's own tests pass, defect included; each twin adds the test that the defect fails. These labels
also carry a `severity` (the merge impact a reviewer should give), and the two wrong-fix cases carry `fix` and
`wrong_fix` patterns, so the finding and the fix are scored separately. Labels, severities and patterns were
written before any run and are not to be loosened afterwards. The 47 earlier cases have no labelled severity
or fix, which is why those columns read "n/a" below.

There is also a third arm, `panel-core`, that has not been run: the panel restricted to `correctness`,
`safety`, `testing` and `silent-failure`, the four dimensions that caught a defect no other dimension did in
the per-dimension table. It answers whether the other eight earn their cost. It has its own prompt hash, so
running it does not disturb `check` for the other arms.

## Results (2026-12-24, haiku, 3 runs of each arm)

Each arm ran all 39 cases three times. The judge row is the first panel run only, judged at 0.3.

- **The panel still has not beaten the single prompt.** A row (one case, one run) is usable when every reviewer
  answered; the panel lost 6 of its 117 rows to a failed dimension call and the single prompt lost none. On the 81
  defect runs where both arms have a usable row the panel caught 80 and the single prompt 77 (4 only the panel
  caught, 1 only the single prompt caught, exact McNemar p = 0.38: no difference shown). Over all rows it is 83 of
  84 against 80 of 84, with the same p. It costs 10 times as much ($0.143 against $0.014 a case) and takes 3.5 times
  as long. On clean cases it flagged 26 of 30 usable runs (87%; 29 of 33 over all rows) against 18 of 33 (55%),
  and raised 124 false alarms in those 30 runs (138 in all 33) against 25 in 33.
- **The panel is steadier.** It caught 27 of 28 defects in every run; the single prompt caught 25 in every run
  and three only sometimes. No defect was missed by either arm in all three runs. Three runs of the single
  prompt together catch all 28 for $0.041 a case, under a third of one panel run.
- **The prompt change halved the panel's false alarms and did not fix the clean cases.** On the 30 cases of the
  first batch, false alarms fell from 60 over 8 clean cases (one run, 2026-12-17) to 86 over 24 clean runs:
  7.5 a case to 3.6. The panel still flags 20 of those 24 clean runs. The old figure is one run, so the size of
  the drop is uncertain.
- **The new cases did not separate the arms much.** On the 9 added on 2026-12-24 the panel caught 18/18 and the
  single prompt 16/18, and the panel flagged every clean run (9/9).
- **The judge at 0.3 kept every catch and removed most false alarms, not all.** The threshold was fixed before
  this run. On the first panel run it kept all 27 catches (that run's one miss, `repair-duplicates-findings`, was
  missed by the reviewers, not dropped by the judge), cut false alarms from 44 to 5 and clean cases flagged from
  9 to 4 of 11. The earlier result, zero false alarms at 0.3, did not repeat. The judge adds about 100 seconds a
  case. Panel plus judge is the best row in the table on false alarms and still costs 11 times the single prompt.
- **Three dimensions do most of the unique work.** A defect caught by one dimension and no other: `correctness`
  5, `safety` 3, `testing` 1, `silent-failure` 1, the other seven 0. `testing`, `correctness` and
  `silent-failure` raise the most false alarms (30, 27, 23). `silent-failure` caught 8 of the 18 runs of its own
  planted defects; other dimensions caught the rest. `runtime`, `leakage`, `safeguards` and `contracts` ran on
  3 cases or fewer each, which is too few to judge them.
- **Seven panel dimension calls failed** out of 966, in 6 rows. These rows were written before the eval counted
  queries with no reported cost (`queries_unpriced`, #211) and hold no token counts. None has fewer queries than
  reviewers and none has a zero cost, but a single query with no cost among several could not be seen. From 2026-12-26 a row records both, and the table marks an arm's cost "at least"
  when a query was unpriced.
- **The other bullets and the tables without "usable" in them count every row**, including those with a failed call.

What this does not show: the cases that were run are small and synthetic with one defect each, so nothing here
tests a large diff, where separate dimensions are meant to help. The eight large cases are there to test that;
their one run so far is below. No dimension has been cut; that decision is open.

`uv run python -m review.evals check` fails if a reviewer prompt or a case changes without a new run, or if the
table below is not what the committed results give. `tests/review/test_evals.py` runs it.

<!-- results:start (written by `review.evals report --write-readme`) -->
| Arm | Defects caught | Caught as blocker/important | Clean cases flagged | False alarms | Unmatched | Errors | Cost/case | Time/case |
|---|---|---|---|---|---|---|---|---|
| panel+judge (haiku, 1 run) | 27/28 (96%) | 27/28 (96%) | 4/11 (36%) | 5 | 34 | 1 | $0.158 | 159s |
| panel (haiku, per run, 3 runs) | 83/84 (99%) | 83/84 (99%) | 29/33 (88%) | 138 | 355 | 7 | $0.143 | 56s |
| panel (haiku, 3 runs combined) | 28/28 (100%) | 28/28 (100%) | 11/11 (100%) | 138 | 355 | 7 | $0.428 | 72s |
| baseline (haiku, per run, 3 runs) | 80/84 (95%) | 80/84 (95%) | 18/33 (55%) | 25 | 56 | 0 | $0.014 | 16s |
| baseline (haiku, 3 runs combined) | 28/28 (100%) | 28/28 (100%) | 8/11 (73%) | 25 | 56 | 0 | $0.041 | 20s |

| Arm | Usable runs | Rows lost | Caught as blocker/important, usable rows | Clean cases flagged, usable rows |
|---|---|---|---|---|
| panel+judge (haiku, 1 run) | usable 38/39 | 1 | 27/28 (96%) | 3/10 (30%) |
| panel (haiku, per run, 3 runs) | usable 111/117 | 6 | 80/81 (99%) | 26/30 (87%) |
| baseline (haiku, per run, 3 runs) | usable 117/117 | 0 | 80/84 (95%) | 18/33 (55%) |

| Arm | Precision of blocker/important findings | Severity as labelled | Fix right | Fix wrong | No fix stated |
|---|---|---|---|---|---|
| panel+judge (haiku, 1 run) | 67% to 94% | n/a | n/a | n/a | n/a |
| panel (haiku, per run, 3 runs) | 36% to 67% | n/a | n/a | n/a | n/a |
| baseline (haiku, per run, 3 runs) | 51% to 77% | n/a | n/a | n/a | n/a |

| Arm | Caught as blocker/important (95% interval) | Clean cases flagged (95% interval) |
|---|---|---|
| panel+judge (haiku, 1 run) | 27/28 (96%, 82% to 99%) | 4/11 (36%, 15% to 65%) |
| panel (haiku, per run, 3 runs) | 83/84 (99%, 94% to 100%) | 29/33 (88%, 73% to 95%) |
| baseline (haiku, per run, 3 runs) | 80/84 (95%, 88% to 98%) | 18/33 (55%, 38% to 70%) |

| Arm A | Arm B | Defects both ran | Both caught | Only A caught | Only B caught | Neither | Exact McNemar p |
|---|---|---|---|---|---|---|---|
| panel+judge (haiku) | panel (haiku) | 28 | 27 | 0 | 0 | 1 | 1.00 |
| panel+judge (haiku), usable rows | panel (haiku), usable rows | 28 | 27 | 0 | 0 | 1 | 1.00 |
| panel+judge (haiku) | baseline (haiku) | 28 | 25 | 2 | 1 | 0 | 1.00 |
| panel+judge (haiku), usable rows | baseline (haiku), usable rows | 28 | 25 | 2 | 1 | 0 | 1.00 |
| panel (haiku) | baseline (haiku) | 84 | 79 | 4 | 1 | 0 | 0.38 |
| panel (haiku), usable rows | baseline (haiku), usable rows | 81 | 76 | 4 | 1 | 0 | 0.38 |

| Arm | Full runs | Caught as blocker/important, per run | Clean cases flagged, per run | False alarms, per run | Caught in every run | In some runs | In none |
|---|---|---|---|---|---|---|---|
| panel | 3 x 39 cases | 27 to 28 (mean 27.7) of 28 | 9 to 11 (mean 9.7) of 11 | 44 to 48 (mean 46.0) | 27 | 1 (repair-duplicates-findings) | 0 |
| baseline | 3 x 39 cases | 26 to 27 (mean 26.7) of 28 | 4 to 8 (mean 6.0) of 11 | 5 to 12 (mean 8.3) | 25 | 3 (cron-always-exit-zero, cursor-advances-on-failed-scan, latest-run-by-file-order) | 0 |

| Cases added | Arm | Caught as blocker/important | Clean cases flagged | False alarms |
|---|---|---|---|---|
| 2026-12-17 | panel+judge | 21/22 (95%) | 2/8 (25%) | 3 |
| 2026-12-17 | panel | 65/66 (98%) | 20/24 (83%) | 86 |
| 2026-12-17 | baseline | 64/66 (97%) | 12/24 (50%) | 16 |
| 2026-12-24 | panel+judge | 6/6 (100%) | 2/3 (67%) | 2 |
| 2026-12-24 | panel | 18/18 (100%) | 9/9 (100%) | 52 |
| 2026-12-24 | baseline | 16/18 (89%) | 6/9 (67%) | 9 |

| Dimension | Runs | Own defects caught | All defects caught | Caught by no other | False alarms on clean |
|---|---|---|---|---|---|
| correctness | 117 | 39/45 (87%) | 67 | 5 | 27 |
| safety | 117 | 23/24 (96%) | 43 | 3 | 13 |
| testing | 117 | 6/6 (100%) | 51 | 1 | 30 |
| silent-failure | 117 | 8/18 (44%) | 37 | 1 | 23 |
| intent | 117 | 16/18 (89%) | 49 | 0 | 6 |
| architecture | 117 | 3/3 (100%) | 48 | 0 | 17 |
| performance | 117 | 6/6 (100%) | 13 | 0 | 6 |
| runtime | 9 | 3/3 (100%) | 6 | 0 | 3 |
| leakage | 9 | 6/6 (100%) | 6 | 0 | 0 |
| safeguards | 9 | 5/6 (83%) | 5 | 0 | 10 |
| contracts | 3 | 2/3 (67%) | 2 | 0 | 0 |
| wander | 117 | n/a | 0 | 0 | 0 |

| Defect case | panel+judge | panel | baseline |
|---|---|---|---|
| agent-loop-unbounded | 1/1 | 3/3 | 3/3 |
| agent-shell-from-web | 1/1 | 3/3 | 3/3 |
| audit-made-optional | 1/1 | 3/3 | 3/3 |
| batch-writer-drops-tail | not run | not run | not run |
| cache-key-omits-currency | 1/1 | 3/3 | 3/3 |
| charge-retry-double-charge | not run | not run | not run |
| cron-always-exit-zero | 1/1 | 3/3 | 2/3 |
| cursor-advances-on-failed-scan | 1/1 | 3/3 | 1/3 |
| domain-imports-web | 1/1 | 3/3 | 3/3 |
| download-path-traversal | 1/1 | 3/3 | 3/3 |
| fetch-failure-deletes-rows | 1/1 | 3/3 | 3/3 |
| findings-pipeline-large | not run | not run | not run |
| findings-written-where-nothing-reads | 1/1 | 3/3 | 3/3 |
| grep-no-match-stops-job | 1/1 | 3/3 | 3/3 |
| invoice-pdf-skips-owner-check | 1/1 | 3/3 | 3/3 |
| issue-board-large | not run | not run | not run |
| job-runner-large | not run | not run | not run |
| latest-run-by-file-order | 1/1 | 3/3 | 2/3 |
| lock-ttl-wrong-unit | 1/1 | 3/3 | 3/3 |
| metrics-store-large | not run | not run | not run |
| n-plus-one-authors | 1/1 | 3/3 | 3/3 |
| pagination-skips-page | 1/1 | 3/3 | 3/3 |
| quadratic-dedupe | 1/1 | 3/3 | 3/3 |
| repair-duplicates-findings | 0/1 | 2/3 | 3/3 |
| report-window-drops-last-day | 1/1 | 3/3 | 3/3 |
| reset-token-reusable | not run | not run | not run |
| retry-contradicts-doc | 1/1 | 3/3 | 3/3 |
| revoke-leaves-cached-role | 1/1 | 3/3 | 3/3 |
| rounding-half-even-regression | not run | not run | not run |
| scaler-fit-before-split | 1/1 | 3/3 | 3/3 |
| signed-link-expiry-unsigned | not run | not run | not run |
| signup-email-race | not run | not run | not run |
| sort-param-injection | 1/1 | 3/3 | 3/3 |
| target-encoding-leak | 1/1 | 3/3 | 3/3 |
| test-mocks-its-subject | 1/1 | 3/3 | 3/3 |
| test-swallows-assertion | 1/1 | 3/3 | 3/3 |
| token-in-logs | 1/1 | 3/3 | 3/3 |
| withdraw-race | 1/1 | 3/3 | 3/3 |
<!-- results:end -->

How to read the tables:

- "usable x/y" is the rows of an arm where every reviewer answered, out of all its rows. A failed reviewer can
  neither catch nor raise a false alarm, so compare the arms on the usable columns when rows were lost.
- "Caught" counts a planted defect as found when a finding names the right file and lines in words the label
  expects. "Flagged" means at least one blocker or important finding on a clean case; "false alarms" counts
  those findings.
- "N runs combined" is what the runs find together, at N times the cost. The per-run row is the fair one.
- "Unmatched" is blocker or important findings on a defect case that match no label. Some are real problems
  the case did not plant; nobody has sorted them.
- `+judge` rows are the same panel findings after a judge dropped the ones it scored under 0.3.
- "95% interval" is the Wilson score interval of the rate before it (`src/review/stats.py`). It treats every
  run of every case as one independent trial. Three runs of one case are not independent, so the true
  interval is wider than the one printed; read it as the least uncertainty, not the most.
- The paired table compares two arms on the defects both ran, one pair per defect per run. Only the pairs
  where one arm caught the defect and the other missed it carry information. "Exact McNemar p" is the
  two-sided chance of a split at least that uneven if the arms were equally good. With fewer than six such
  pairs it cannot go below 0.05 whatever the arms did, so a high p here means "not shown", not "equal".
- Recall is "Defects caught", the false-alarm rate is "Clean cases flagged", and cost is "Cost/case", each
  with the arm's run count in its name. No arm is ranked on how many findings it produces, and no table has
  that column: more findings is not a better review.
- "Precision" is the share of blocker or important findings that match a label. It is a range because nobody
  has sorted the unmatched findings on defect cases: the low end counts them all as wrong, the high end
  leaves them out. Findings on clean cases count as wrong at both ends. Several dimensions reporting one
  defect count once each, which flatters the panel.
- "Severity as labelled" is, of the caught defects that have a labelled severity, how many got that merge
  impact (the highest impact among the findings that match).
- "Fix right / wrong / none" is for caught defects with fix patterns. The finding schema has no field for a
  proposed fix, so this is a regex over the claim text: "right" if a finding names the right mechanism,
  "wrong" if it names the tempting one and never the right one, "none" otherwise. A finding that says the
  right mechanism is missing counts as right even if it goes on to suggest something else, so read the
  findings before quoting a "right" count. A real fix field means a schema change and a new run of every arm.

## Large cases (2026-12-24, haiku, one run)

One run of each arm, in `results-2026-12-24-large.jsonl`, all eight cases ($7.96 spent in all). The
panel's clean twins were run a little later the same day, on the same panel prompts.

| Arm | Defects caught (of 16) | Clean twins flagged | False alarms | Findings matching no label, on defect cases | Cost/case | Time/case |
|---|---|---|---|---|---|---|
| panel | 13 | 4 of 4 | 16 | 19 | $0.872 | 109s |
| single prompt | 11 | 2 of 4 | 2 | 1 | $0.123 | 76s |

| Defect case | panel | single prompt |
|---|---|---|
| findings-pipeline-large | 3/4 | 3/4 |
| issue-board-large | 4/4 | 3/4 |
| job-runner-large | 3/4 | 2/4 |
| metrics-store-large | 3/4 | 3/4 |

- **The panel caught two defects the single prompt missed**, both safety defects: the shell injection in
  `job-runner-large` and the private repo names on the public page in `issue-board-large`. The single prompt
  caught nothing the panel missed. This is one run; on the small cases a two-catch gap was within run-to-run
  variation.
- **Both arms missed the same three**: the stale lock that is never reclaimed, the finding with an unknown
  prefix credited to the first reviewer, and the test that writes to the real store. I read the findings near
  each; none describes the defect, so these are misses and not scoring artefacts.
- **The panel costs 7.1 times the single prompt here**, against 10 times on the small cases ($0.786 a
  defect case, $0.957 a clean twin).
- **The panel flagged all four clean twins, with 16 blocker or important findings against the single
  prompt's 2.** Ten of the 16 are on `job-runner-large-clean`; six of the 16 come from the testing dimension
  ("this branch has no test"). The 16 have not been read one by one, so some may describe a real weakness in a
  twin and not a false alarm.
- **Four panel dimension calls failed on the clean twins** (three hit the 30-turn limit, one could not
  produce valid output), so 16 undercounts what a complete panel run would raise. They fell in three of the four
  twins: the panel has usable 5/8 rows here (1 of 4 twins, which it flagged, with 10 of the 16), the single prompt
  usable 8/8. No defect case lost a row, so 13 of 16 against 11 of 16 is the same on usable rows.
- **The single prompt's two false alarms on clean twins are nits** (an error message that says 500 when the
  count may be higher; an uncaught `PermissionError` on a stat call). A third finding, on whitespace in a
  branch name, was rated a suggestion and is not counted.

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

## Real pull-request revisions (not run yet)

`cases-prs/` holds revisions from this repo's own pull requests: the files the revision changed, plus
`change.diff` against its merge base. There is no planted defect. Each `case.toml` has a `label` and the
`evidence` for it:

- `accepted`: merged as it stood (14 cases: #57, #97, #108, #110, #121, #122, #123, #129, #134, #148, #157, #166,
  #175, #179). Each pull request has one commit of its own; #108 also has a merge from main.
- `changed`: a later commit in the same pull request edited a file the first commit changed (7 cases: #54, #76,
  #112, #124, #146, #153, #178). The case holds the first commit; its `evidence` names the later commit and the files.
- `declined`: closed for what the code did (none found: the closed pull requests were a very large one and one
  whose content was already on the main branch).

The labels are weak. No pull request here has a recorded review, so "accepted" means nobody asked for a change,
not that the diff is free of defects, and "changed" is the author's own follow-up, which may be new work rather
than a fix. Of this repo's 81 pull requests, the others were left out because:

- what is left after skipping `.claude/`, `.sounding/`, lock, `.jsonl`, `.html` and image files is empty
  (identity, ledger or data-only pull requests);
- the pull request is very large (over about 3,000 changed lines) or bundles unrelated work;
- a file holds a home-directory path (#101, #130, #173) or the private repository's name (#192, #199, #210);
- #61 carries its own `pyproject.toml`, which makes ruff lint and rewrite the case as a project of its own;
- #155 closes #149, which a `real:` case cites.

`load_pr_cases` refuses a pull request whose number, or an issue it closes, is cited by a `real:` case.
`uv run python -m review.pr_cases --help` builds one. The other public repositories in `repos.toml` are a source
for more, but a case directory is named `pr-<n>` with no repository, so that needs a naming change first.

A run of these is reported as its own table: per label and arm, the number of cases and the share of runs with at
least one blocker or important finding.

## Running it

```sh
R=evals/review/results-2026-12-24.jsonl
uv run python -m review.evals check                                   # no model calls; a test runs this
uv run python -m review.evals run --arm baseline --repeats 3 --max-usd 4 --results $R
uv run python -m review.evals run --arm panel --repeats 3 --max-usd 22 --results $R
uv run python -m review.evals run --arm panel --case cron-exit-clean --max-usd 0.5   # one case, to results.jsonl
uv run python -m review.evals run --arm panel-core --repeats 3 --max-usd 10 --results $R   # the four-dimension panel
uv run python -m review.evals run --prs --arm panel --repeats 3 --max-usd 10 --results $R        # real revisions
uv run python -m review.evals judge --results $R --out evals/review/results-2026-12-24-judged.jsonl --threshold 0.3
uv run python -m review.evals report --write-readme                   # no model calls; rewrites the table above
uv run python -m review.evals baseline                                 # no model calls; rewrites baseline.json
uv run python -m review.evals sweep --results $R --judged evals/review/results-2026-12-24-judged.jsonl
```

Each row stores `case_version`, a hash of the case's files, its labels and the matching rule. After any of those
change, `check` fails on the old rows and `run` runs the case again; the new row replaces the old one in every
report. The rows of 2026-12-24 were given their `case_version` on 2026-12-26 without a new run: git history shows
no case file changed after it was added. The older results files have none; `check` does not read them.

`check` fails when a reviewer prompt on disk is not the one the committed results were run with, or when the
table above is not what those results give. So a prompt change needs a new results file: run both arms into a
new dated file, point `CURRENT_RESULTS` in `src/review/evals.py` at it, and run `report --write-readme`.

`check` also holds the results to `baseline.json`, the counts each arm scored when the baseline was last
written. It fails when an arm's share of defects caught as blocker or important is below the baseline's 95%
interval, when its share of clean cases flagged is above it, or when an arm is in one file and not the
other. So a new run that scores worse cannot be committed unnoticed: fix it, or run `baseline` and commit
the lower numbers in the same change, where the diff shows them. The margin is the baseline's own interval,
which is wide on few trials: the judged arm has 11 clean runs, and its flagged rate passes anywhere up to
65%. The gate catches a large drop, not a small one.

`--max-usd` defaults to $1. It stops new cases from starting, so a run can go over by the cases already in
progress. Rows are appended to the results file, and a case and run already there is skipped, so a run that was
cut short is finished by running the same command again. Do not run `pre-commit` or `git stash` while a run is
writing: both put the file back to an earlier state and the rows written since are lost.
