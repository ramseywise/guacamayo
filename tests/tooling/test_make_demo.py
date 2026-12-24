"""`make demo` builds a sample page from made-up data, and only ever in its own folder."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "src" / "tools" / "make_demo.py"
TODAY = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


def _load():
    spec = importlib.util.spec_from_file_location("make_demo", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(out: Path, home: Path, *flags: str) -> subprocess.CompletedProcess[str]:
    """Run the script with an empty home folder: no session history, no settings."""
    home.mkdir(exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k not in {"ANTHROPIC_API_KEY", "GH_TOKEN"}}
    env["HOME"] = str(home)
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--out", str(out), *flags],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO_ROOT,
        env=env,
    )


@pytest.fixture(scope="module")
def demo(tmp_path_factory: pytest.TempPathFactory) -> tuple[subprocess.CompletedProcess[str], Path]:
    root = tmp_path_factory.mktemp("demo")
    out = root / "sandbox"
    return _run(out, root / "home"), out


def test_demo_builds_a_page_with_an_empty_home_folder(
    demo: tuple[subprocess.CompletedProcess[str], Path],
) -> None:
    result, out = demo
    assert result.returncode == 0, result.stderr[-2000:]
    page = (out / "docs" / "dashboard.html").read_text()
    assert "Sample data" in page
    assert "could not be computed" not in page


def test_demo_page_holds_numbers_from_the_made_up_sessions(
    demo: tuple[subprocess.CompletedProcess[str], Path],
) -> None:
    result, out = demo
    made = int(result.stdout.split("demo: ")[1].split(" made-up sessions")[0])
    assert made > 0
    assert (out / "sessions.db").stat().st_size > 0
    module = _load()
    emptied = module.blank_page(REPO_ROOT / "docs" / "dashboard.html", out / "blank.html")
    filled = (out / "docs" / "dashboard.html").stat().st_size
    assert emptied > 0
    assert filled > (out / "blank.html").stat().st_size, "no region was written"


def test_demo_page_holds_nothing_from_this_machine(
    demo: tuple[subprocess.CompletedProcess[str], Path],
) -> None:
    _, out = demo
    page = (out / "docs" / "dashboard.html").read_text()
    assert "/Users/" not in page
    assert str(Path.home()) not in page


def test_demo_refuses_a_folder_it_did_not_make(tmp_path: Path) -> None:
    out = tmp_path / "mine"
    out.mkdir()
    keep = out / "notes.txt"
    keep.write_text("not a sandbox")
    result = _run(out, tmp_path / "home")
    assert result.returncode == 1
    assert "not replacing it" in result.stderr
    assert keep.read_text() == "not a sandbox"


def test_pipeline_only_refuses_a_folder_it_did_not_make(tmp_path: Path) -> None:
    out = tmp_path / "mine"
    out.mkdir()
    result = _run(out, tmp_path / "home", "--pipeline-only")
    assert result.returncode == 1
    assert not (out / "docs").exists()


def test_same_day_gives_the_same_sessions(tmp_path: Path) -> None:
    module = _load()
    first, second = tmp_path / "a", tmp_path / "b"
    assert module.write_sample_sessions(first, TODAY) == module.write_sample_sessions(second, TODAY)
    files = sorted(p.relative_to(first) for p in first.rglob("*.jsonl"))
    assert files
    assert files == sorted(p.relative_to(second) for p in second.rglob("*.jsonl"))
    for rel in files:
        assert (first / rel).read_bytes() == (second / rel).read_bytes(), rel
