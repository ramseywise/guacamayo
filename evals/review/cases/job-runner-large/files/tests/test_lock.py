import json
import os
import subprocess
import sys

import pytest

from jobrunner.lock import LockHeld, acquire, is_stale, read_info


def _write_lock(path, pid, started):
    path.write_text(json.dumps({"pid": pid, "started": started}))


def _dead_pid() -> int:
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    return child.pid


def test_acquire_records_pid_and_start_time(tmp_path):
    path = tmp_path / "locks" / "a.lock"
    lock = acquire(path, 3600, now=1000.0)
    info = read_info(path)
    assert (info.pid, info.started) == (os.getpid(), 1000.0)
    lock.release()
    assert not path.exists()


def test_second_acquire_is_refused_while_the_first_is_held(tmp_path):
    path = tmp_path / "a.lock"
    acquire(path, 3600)
    with pytest.raises(LockHeld) as held:
        acquire(path, 3600)
    assert held.value.holder_pid == os.getpid()


def test_old_lock_is_stale_even_if_the_pid_is_alive(tmp_path):
    path = tmp_path / "a.lock"
    _write_lock(path, os.getpid(), started=1000.0)
    assert is_stale(path, max_age_seconds=60, now=2000.0)


def test_lock_of_a_dead_pid_is_stale(tmp_path):
    path = tmp_path / "a.lock"
    _write_lock(path, _dead_pid(), started=1000.0)
    assert is_stale(path, max_age_seconds=3600, now=1010.0)


def test_recent_lock_of_a_live_pid_is_not_stale(tmp_path):
    path = tmp_path / "a.lock"
    _write_lock(path, os.getpid(), started=1000.0)
    assert not is_stale(path, max_age_seconds=3600, now=1010.0)


def test_unreadable_lock_is_judged_by_file_age(tmp_path):
    path = tmp_path / "a.lock"
    path.write_text("")
    mtime = path.stat().st_mtime
    assert not is_stale(path, max_age_seconds=60, now=mtime + 5)
    assert is_stale(path, max_age_seconds=60, now=mtime + 120)
