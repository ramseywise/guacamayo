import shlex
import sys
from pathlib import Path

from jobrunner import spawn
from jobrunner.config import Job
from jobrunner.spawn import output_fingerprint


def _job(tmp_path, command):
    return Job("demo", command, (), tmp_path / "out.txt", timeout_seconds=30.0)


def test_run_job_reports_the_exit_code(tmp_path):
    command = f"{shlex.quote(sys.executable)} -c 'import sys; sys.exit(int(sys.argv[1]))'"
    result = spawn.run_job(_job(tmp_path, command), ["3"])
    assert result.returncode == 3


def test_fingerprint_is_none_for_a_missing_file(tmp_path):
    assert output_fingerprint(tmp_path / "missing") is None


def test_fingerprint_changes_when_the_file_is_rewritten(tmp_path):
    path = Path(tmp_path / "out.txt")
    path.write_text("one")
    first = output_fingerprint(path)
    path.write_text("three")
    assert output_fingerprint(path) != first
