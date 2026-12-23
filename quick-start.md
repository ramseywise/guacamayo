# Quick start

## See it run

```console
$ make demo
$ open data/demo/docs/dashboard.html
```

Needs [uv](https://docs.astral.sh/uv/). No API key, no other repo, no session history.
The page is built from made-up sessions by the same pipeline the daily job runs.

## Check a clone

```console
$ uv sync --group dev
$ make test      # the whole suite
$ make lint      # ruff, plus the lifecycle skills CLAUDE.md names
$ make gate      # complexity baseline and Markdown links
```

## Run it on your own sessions

1. Clone librarian to `~/workspace/librarian`. It owns the sessions store
   (see [docs/architecture/ownership.md](docs/architecture/ownership.md)).
2. List the repos to cover in `repos.toml`. A repo marked `visibility = "private"` is
   kept off the dashboard.
3. `uv run telemetry --facts`, then open `docs/dashboard.html`.
4. On macOS, `scripts/install-jobs.sh` installs the four scheduled jobs for this clone.
   `--no-load` writes the job files without starting them.

`docs/dashboard.html` is a tracked file in a public repo. Read
[what the page takes](docs/architecture/ownership.md#what-the-page-takes) before
committing a page built from your own sessions.

## The identity side

The lifecycle skills (`/meta-wake`, `/meta-grow`, `/meta-dream`) and how the identity was
formed are described in [docs/system.md](docs/system.md). This repo is one live instance;
it is not a template to install.
