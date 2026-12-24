# jobrunner

A small runner for scheduled jobs. A system scheduler (cron, launchd) calls it with a job
name; it starts the job's external command, records what happened, and reports each job's
last run.

    python -m jobrunner.cli --config jobs.toml run nightly-backup [--arg VALUE ...]
    python -m jobrunner.cli --config jobs.toml status

## Config

```toml
state_dir = "state"              # lock, stamp and log files; relative to this file
max_lock_age_seconds = 3600

[jobs.nightly-backup]
command = "python3 scripts/backup.py"
args = ["--target", "archive"]   # optional, always passed
output = "archive/latest.tar"    # file the command is expected to write
timeout_seconds = 600            # optional; must be less than max_lock_age_seconds
```

Job names are lowercase letters, digits, `-` and `_`. `run` refuses a name that is not in
the config. `--arg` values are added after the configured `args`; every value reaches the
command as one separate argument, unchanged.

## Behaviour

- **Lock.** One run of a job at a time. The lock file records the pid and start time of its
  holder. A lock older than `max_lock_age_seconds`, or whose pid is no longer running, is
  taken over. A live, recent lock makes the run exit 0 and log `skipped_locked`.
- **Once per day.** A job counts as done for the day only if its command exited 0 and its
  declared output file changed (modification time or size) during the run. Once done, later
  calls that day log `skipped_done` and exit 0. A run that did not count as done may be
  retried the same day.
- **Action log.** Every call appends one JSON line to `state_dir/actions.jsonl`: `run`
  (with `outcome` `done` or `failed` and a `reason`), `skipped_done` or `skipped_locked`.
  The log is never rewritten.
- **Status.** `status` prints, for each configured job, the time and outcome of its last
  `run` entry, or `never run`. Log lines that cannot be parsed are counted and reported.
- **Exit codes.** 0 done or skipped, 1 the run failed, 2 bad config or unknown job.
