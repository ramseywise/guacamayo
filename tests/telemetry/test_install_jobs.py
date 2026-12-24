"""The committed launchd plists are templates; the installer makes them concrete."""

from __future__ import annotations

import plistlib
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALLER = REPO_ROOT / "src" / "tools" / "jobs" / "install-jobs.sh"
TEMPLATES = sorted((REPO_ROOT / "src" / "tools" / "jobs").glob("*.plist"))
JOBS = [
    "com.wiseer.eval-runner.plist",
    "com.wiseer.guacamayo.board.plist",
    "com.wiseer.guacamayo.retro.plist",
    "com.wiseer.guacamayo.sweep.plist",
    "com.wiseer.guacamayo.telemetry.plist",
]
_COMMENT = re.compile(r"<!--(.*?)-->", re.DOTALL)


def _install(dest: Path, home: Path) -> subprocess.CompletedProcess[str]:
    home.mkdir(exist_ok=True)
    return subprocess.run(
        [str(INSTALLER), "--dest", str(dest), "--no-load"],
        capture_output=True,
        text=True,
        check=False,
        env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
    )


def test_every_job_has_a_template() -> None:
    assert [t.name for t in TEMPLATES] == JOBS


def test_committed_plists_hold_no_home_directory() -> None:
    for template in TEMPLATES:
        assert "/Users/" not in template.read_text(), template.name


@pytest.mark.parametrize("template", TEMPLATES, ids=lambda t: t.name)
def test_template_is_well_formed_xml(template: Path) -> None:
    """A double hyphen inside an XML comment is not allowed.

    plutil accepts it, so a template can pass on a Mac and still be invalid. plistlib
    uses a strict parser and runs on every platform.
    """
    for comment in _COMMENT.findall(template.read_text()):
        assert "--" not in comment, f"{template.name}: '--' inside a comment"
    with template.open("rb") as handle:
        job = plistlib.load(handle)
    assert job["Label"] == template.name.removesuffix(".plist")


def test_installer_renders_every_job_into_a_clean_folder(tmp_path: Path) -> None:
    dest = tmp_path / "does" / "not" / "exist" / "yet"
    result = _install(dest, tmp_path / "home")
    assert result.returncode == 0, result.stderr

    rendered = sorted(dest.glob("*.plist"))
    assert [p.name for p in rendered] == JOBS
    for path in rendered:
        text = path.read_text()
        assert "__REPO__" not in text and "__HOME__" not in text
        with path.open("rb") as handle:
            job = plistlib.load(handle)
        assert job["Label"] == path.name.removesuffix(".plist")
        assert job["WorkingDirectory"] == str(REPO_ROOT)
        script = next(a for a in job["ProgramArguments"] if a.startswith(str(REPO_ROOT)))
        assert Path(script).is_file(), f"{path.name} runs a script that does not exist"
        assert job["StandardOutPath"].startswith(str(REPO_ROOT / "logs"))
        assert job["StandardErrorPath"].startswith(str(REPO_ROOT / "logs"))


@pytest.mark.skipif(shutil.which("plutil") is None, reason="plutil is macOS only")
def test_rendered_plists_pass_plutil_lint(tmp_path: Path) -> None:
    """The macOS check, on top of the strict parse above. CI runs it on a Mac."""
    dest = tmp_path / "agents"
    assert _install(dest, tmp_path / "home").returncode == 0
    for path in sorted(dest.glob("*.plist")):
        lint = subprocess.run(
            ["plutil", "-lint", str(path)], capture_output=True, text=True, check=False
        )
        assert lint.returncode == 0, lint.stdout + lint.stderr


def test_running_the_installer_twice_gives_the_same_files(tmp_path: Path) -> None:
    dest = tmp_path / "agents"
    assert _install(dest, tmp_path / "home").returncode == 0
    first = {p.name: p.read_bytes() for p in dest.glob("*.plist")}
    assert _install(dest, tmp_path / "home").returncode == 0
    assert {p.name: p.read_bytes() for p in dest.glob("*.plist")} == first


def test_installer_fails_when_it_cannot_write(tmp_path: Path) -> None:
    """A destination that is a file, not a folder: no job may be reported installed."""
    dest = tmp_path / "agents"
    dest.write_text("in the way")
    result = _install(dest, tmp_path / "home")
    assert result.returncode != 0
    assert "installed" not in result.stdout

    dest.unlink()
    retry = _install(dest, tmp_path / "home")
    assert retry.returncode == 0, retry.stderr
    assert len(list(dest.glob("*.plist"))) == len(JOBS)


def test_installer_rejects_unknown_arguments() -> None:
    result = subprocess.run([str(INSTALLER), "--bogus"], capture_output=True, check=False)
    assert result.returncode == 2


CHECKER = REPO_ROOT / "src" / "tools" / "check_job_files.py"


def _check(rendered: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["python3", str(CHECKER), str(rendered)], capture_output=True, text=True, check=False
    )


def test_the_ci_check_passes_the_rendered_job_files(tmp_path: Path) -> None:
    dest = tmp_path / "agents"
    assert _install(dest, tmp_path / "home").returncode == 0

    result = _check(dest)

    assert result.returncode == 0, result.stderr
    assert f"{len(JOBS)} job files" in result.stdout


def test_the_ci_check_names_a_broken_and_a_missing_job_file(tmp_path: Path) -> None:
    dest = tmp_path / "agents"
    assert _install(dest, tmp_path / "home").returncode == 0
    (dest / JOBS[0]).write_text("<plist><dict><key>Label")
    (dest / JOBS[-1]).unlink()

    result = _check(dest)

    assert result.returncode == 1
    assert f"{JOBS[0]}: not a property list" in result.stderr
    assert "expected" in result.stderr
