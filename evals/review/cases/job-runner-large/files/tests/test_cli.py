import json
import os
import shlex
import sys
from datetime import date

from jobrunner import actions, cli
from jobrunner.lock import acquire

TODAY = date(2026, 12, 24)

WRITER = "import sys, time; open(sys.argv[1], 'w').write(str(time.time_ns()))"
FAILER = "import sys; sys.exit(4)"
QUIET = "pass"


def _python(code: str) -> str:
    return f"{shlex.quote(sys.executable)} -c {shlex.quote(code)}"


def _config(tmp_path, command, args=""):
    path = tmp_path / "jobs.toml"
    path.write_text(
        f"""
max_lock_age_seconds = 3600

[jobs.demo]
command = {json.dumps(command)}
{args}
output = "out.txt"
"""
    )
    return path


def _run(tmp_path, *argv):
    return cli.main(["--config", str(tmp_path / "jobs.toml"), *argv], today=TODAY)


def _log(tmp_path):
    entries, _ = actions.read_all(tmp_path / "state")
    return entries


def test_successful_run_is_logged_and_the_next_call_is_skipped(tmp_path):
    _config(tmp_path, _python(WRITER), f'args = ["{tmp_path / "out.txt"}"]')
    assert _run(tmp_path, "run", "demo") == cli.EXIT_OK
    assert _run(tmp_path, "run", "demo") == cli.EXIT_OK
    entries = _log(tmp_path)
    assert [(e["action"], e.get("outcome")) for e in entries] == [("run", "done"), ("skipped_done", None)]


def test_nonzero_exit_is_a_failed_run(tmp_path):
    _config(tmp_path, _python(FAILER))
    assert _run(tmp_path, "run", "demo") == cli.EXIT_FAILED
    entry = _log(tmp_path)[0]
    assert (entry["outcome"], entry["reason"], entry["returncode"]) == ("failed", "exit 4", 4)


def test_exit_zero_without_a_changed_output_is_a_failed_run(tmp_path):
    _config(tmp_path, _python(QUIET))
    assert _run(tmp_path, "run", "demo") == cli.EXIT_FAILED
    assert _log(tmp_path)[0]["reason"] == "output unchanged"


def test_live_lock_skips_the_run(tmp_path):
    _config(tmp_path, _python(WRITER), f'args = ["{tmp_path / "out.txt"}"]')
    acquire(tmp_path / "state" / "locks" / "demo.lock", 3600)
    assert _run(tmp_path, "run", "demo") == cli.EXIT_OK
    entry = _log(tmp_path)[0]
    assert (entry["action"], entry["holder_pid"]) == ("skipped_locked", os.getpid())
    assert not (tmp_path / "out.txt").exists()


def test_unknown_job_is_a_usage_error(tmp_path):
    _config(tmp_path, _python(QUIET))
    assert _run(tmp_path, "run", "nope") == cli.EXIT_USAGE
    assert _log(tmp_path) == []


def test_status_lists_each_job_with_its_last_run(tmp_path, capsys):
    _config(tmp_path, _python(FAILER))
    assert _run(tmp_path, "status") == cli.EXIT_OK
    assert "never run" in capsys.readouterr().out
    _run(tmp_path, "run", "demo")
    _run(tmp_path, "status")
    assert "failed (exit 4)" in capsys.readouterr().out


def test_status_reports_unreadable_log_lines(tmp_path, capsys):
    _config(tmp_path, _python(QUIET))
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / actions.LOG_NAME).write_text('{"job": "demo"\n')
    _run(tmp_path, "status")
    assert "1 unreadable line(s)" in capsys.readouterr().out
