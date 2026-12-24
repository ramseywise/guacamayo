# metrics

A small pipeline that turns coding-session records into a few dashboard numbers.

Two ingest paths write session rows into one SQLite store; a tiles module reads the
store and computes the numbers; one CLI wires them together.

## Store location

Every command reads and writes the store at `default_store_path()` in `metrics/paths.py`
unless `--store PATH` is given. That default is `$METRICS_STORE` when set, otherwise
`~/.local/share/metrics/sessions.db`. Ingest and tiles must always agree on it, so a
dashboard run straight after an ingest run shows what was just ingested.

## Commands

    python -m metrics.cli ingest-transcripts DIR [--store PATH]
    python -m metrics.cli ingest-notes FILE [--store PATH]
    python -m metrics.cli tiles [--store PATH]

`ingest-transcripts` reads every `*.jsonl` transcript in DIR. A transcript holds one JSON
event per line: `session_start` (`session_id`, `repo`, `ts`), `tool_use`, `compact`
(`tokens`) and `session_end` (`ts`). Other event types are ignored. A transcript that is
malformed is reported on stderr and the command exits 1; the other transcripts are still
ingested.

`ingest-notes` reads a JSON list of `{"session_id", "note"?, "rating"?}`; `rating` is an
integer from 1 to 5. A file with any invalid entry is rejected whole.

`tiles` exits 2 with a message when the store does not exist.

## Who owns which column

The sessions table has one row per `session_id`. The transcript ingest owns `started_at`,
`repo`, `duration_s`, `tool_calls` and `compact_tokens`. The notes importer owns `note`
and `rating`. Each writer sets only its own columns, and neither may erase what the other
wrote: importing notes for a session that already has transcript data leaves that data as
it was, and the reverse.

## Tiles

- sessions: how many rows the store holds.
- average duration: mean of `duration_s` over rows that have one.
- average tool calls: mean of `tool_calls` over rows that have one.
- average compact tokens: `compact_tokens` is NULL for every session recorded before the
  column existed (0 means the session was recorded and never compacted). The tile is
  computed only over rows where the column is recorded, and shows the row count it used.
- average rating: mean of `rating` over rows that have one.

Each tile prints as `name: value (n rows)`, or `name: n/a (0 rows)` when no row qualifies.
