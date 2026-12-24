# board

A small cross-repo issue board. It reads a registry of repositories, fetches their issues and
pull requests through the `gh` command line client, places each issue in a column, counts the
work artifacts kept for it on disk, proposes follow-up actions, and renders a public HTML page.

## Registry

A TOML file with one `[[repos]]` table per repository: `name` (`owner/name`), `path` (the local
clone, relative paths resolve against the registry file) and `visibility` (`public` or `private`).
A malformed entry is an error, not a skipped repo.

## Columns

Each issue is placed in exactly one column:

- `merged`: a linked pull request was merged (it has a `merged_at` time)
- `closed`: the issue is closed and no linked pull request was merged
- `in_review`: the issue is open and has an open linked pull request
- `in_progress`: the issue is open, has no open pull request and carries the `in-progress` label
- `backlog`: everything else

## Client

`GhClient` wraps `gh` and takes an injectable runner, so tests never touch the network. A closed
pull request may have been closed without being merged; `merged_at` is the only merge signal.
To get the pull requests of a repository, call `list_pull_requests` once per repository and index
the result by the issues each one closes. Do not fetch pull requests issue by issue.

## Artifacts

Work artifacts for issue N are the files named `N-*` in `docs/plans` of the repository's clone.
A missing artifacts directory is reported as unknown, never as zero. The page shows a count of
zero as "not started" and a missing directory as "unknown".

## Proposals

`board propose` lists actions for a person to take. An open issue is proposed for closing
(`close_issue`) only when a pull request linked to it was merged.

## Public page

`board render` writes a static HTML page with a section per repository and a list of issues per
column. A private repository is shown as "private repo" with the number of issues in each column,
never its name or its issue titles.
