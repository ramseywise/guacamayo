# Contributing to guacamayo

## What this project is

Guacamayo keeps an AI collaborator's identity and working memory across Claude Code
sessions, and measures how those sessions go: a telemetry package, a dashboard, and a code
review package that runs against any repository. The [README](README.md) has the full
picture.

It is one person's working system, published so the ideas can be read and challenged. Expect
rough edges.

## What you can contribute

- **Questions and criticism of the design**: memory, privacy, telemetry, how experiments are
  judged. An issue is fine for these.
- **The telemetry package** (`src/telemetry/`) and **the review package** (`src/review/`),
  both tested Python.
- **Review checklists** (`.claude/skills/review-*/SKILL.md`).
- **Docs** that are wrong or unclear.

Not open to contribution: anything under `.sounding/`. It is the maintainer's private memory
and is git-ignored on purpose. Never add files from it to a pull request.

## Run it locally

You need Python 3.12 or newer and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run pytest tests/          # all tests
uv run ruff check src/ tests/
```

`make test` runs the whole suite (`uv run pytest tests/ -q`) and `make lint` runs ruff over
`src` and `tests`, after checking the lifecycle skills exist. For the review package alone,
use `make review-test` and `make review-lint`.

The dashboard reads a session store from a
[librarian](https://github.com/ramseywise/librarian) checkout beside this one. Without it the
dashboard commands do not work.

## Propose a change

1. Open an issue first, using one of the templates. Say what is wrong or what you want, and
   why.
2. Branch from `main`. Keep the change to one topic.
3. Add or update a test for any behaviour you change.
4. Open a pull request. The template asks for a summary and a `Closes #N` line for each issue.

## How it is reviewed

The maintainer reviews every pull request. CI must pass. A change to the review dimensions
must update all the places listed under "Review Dimensions" in [CLAUDE.md](CLAUDE.md), or it
fails at dispatch.

Review can be slow. If a week passes with no reply, comment on the pull request.

## Licence

The repository is under the [MIT licence](LICENSE), and contributions are accepted under it.
The wake and handover sequence began as Puffin, a shared experiment credited under "Origin"
in the README.

## Conduct

This project follows the [Contributor Covenant, version 2.1](https://www.contributor-covenant.org/version/2/1/code_of_conduct/)
in issues, pull requests and discussions. Be respectful, disagree with ideas and not with
people, and do not publish anyone's private information.

To report someone's behaviour, contact the maintainer
([@ramseywise](https://github.com/ramseywise)) privately, using the contact details on
that GitHub profile. Do not open a public issue for a conduct report. Reports are kept
confidential.

## Security

Report a vulnerability privately through
[GitHub's security advisories](https://github.com/ramseywise/guacamayo/security/advisories/new),
not in a public issue.
