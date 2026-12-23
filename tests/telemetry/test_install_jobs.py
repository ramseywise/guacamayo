"""The committed launchd plists are templates; the installer makes them concrete."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = sorted((REPO_ROOT / "scripts").glob("*.plist"))


def test_committed_plists_hold_no_home_directory() -> None:
    assert TEMPLATES
    for template in TEMPLATES:
        assert "/Users/" not in template.read_text(), template.name


@pytest.mark.skipif(shutil.which("plutil") is None, reason="plutil is macOS only")
def test_installer_renders_loadable_plists_for_this_clone(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    dest = tmp_path / "agents"
    subprocess.run(
        [str(REPO_ROOT / "scripts" / "install-jobs.sh"), "--dest", str(dest), "--no-load"],
        check=True,
        capture_output=True,
        env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
    )

    rendered = sorted(dest.glob("*.plist"))
    assert [p.name for p in rendered] == [t.name for t in TEMPLATES]
    for path in rendered:
        text = path.read_text()
        assert "__REPO__" not in text and "__HOME__" not in text
        # plutil, not plistlib: the comments hold `--flag` text, which launchd accepts
        # and a strict XML parser does not.
        job = json.loads(
            subprocess.run(
                ["plutil", "-convert", "json", "-o", "-", str(path)],
                check=True,
                capture_output=True,
            ).stdout
        )
        assert job["WorkingDirectory"] == str(REPO_ROOT)
        assert any(arg.startswith(str(REPO_ROOT / "scripts")) for arg in job["ProgramArguments"])
        assert job["StandardOutPath"].startswith(str(REPO_ROOT / "logs"))


def test_installer_rejects_unknown_arguments() -> None:
    result = subprocess.run(
        [str(REPO_ROOT / "scripts" / "install-jobs.sh"), "--bogus"],
        capture_output=True,
        check=False,
    )
    assert result.returncode == 2
