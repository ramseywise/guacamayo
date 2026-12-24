# findings

A small pipeline that turns the raw findings of several code reviewers into one
ranked report, and then removes the temporary git branch the review ran on.

## Input

Each reviewer emits plain dicts with these keys:

| key          | meaning                                                         |
|--------------|-----------------------------------------------------------------|
| `id`         | `<PREFIX>-<number>`, two capital letters, a dash, three digits  |
| `file`       | path of the file the finding is about                           |
| `start_line` | first line, 1 or more                                           |
| `end_line`   | last line, optional, defaults to `start_line`                   |
| `title`      | one-line statement of the claim                                 |
| `category`   | kind of problem, for example `null-handling`                    |
| `severity`   | `nit`, `suggestion`, `important` or `blocker`                   |
| `reviewer`   | optional: the reviewer kind that produced it, for example `safety` |

## Reviewer kinds

The registry (`registry.py`) is the one place reviewer kinds and their id
prefixes are defined: correctness `CR`, safety `SF`, testing `TE`,
silent-failure `SI`, performance `PF`.

## Stages

1. **Validate.** A finding with a missing field, a malformed id, a bad severity
   or bad line numbers is rejected. If it names a reviewer, that reviewer must
   be registered and the id prefix must be the one the registry gives it.
   Rejected findings are not part of the report's findings, but the report
   states how many were rejected and why.
2. **Attribute.** Each finding is credited to the registered reviewer whose
   prefix its id carries. A finding whose prefix matches no registered reviewer
   is credited to `unknown`, which the report counts on its own line.
3. **De-duplicate.** Findings that make the same claim are merged: same file,
   overlapping line ranges, and the same title and category once case,
   punctuation and spacing are normalised. The merged finding keeps the highest
   severity. Findings that merely sit near each other are never merged.
4. **Rank.** Highest severity first, then file, line and id.
5. **Report.** A markdown file with the number of findings per reviewer, the
   number per severity, the number rejected, and the ranked findings.
6. **Clean up.** The review ran on a temporary branch at a recorded commit.
   After the report is written that branch is deleted, but only when its head
   is still the recorded commit. A protected branch (`main`, `master`) is never
   deleted, and deletion is never forced. When cleanup declines, the reason is
   returned and the branch is left alone.

Git is reached through a runner function, so tests need no repository.

## Tests

`python -m pytest -q`
