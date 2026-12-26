"""Every launchd job file is named in the docs that list the scheduled jobs (#202)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
JOBS = sorted(p.stem for p in (REPO / "src" / "tools" / "jobs").glob("*.plist"))
_WORDS = {3: "three", 4: "four", 5: "five", 6: "six", 7: "seven"}


def test_there_are_job_files() -> None:
    assert JOBS


@pytest.mark.parametrize("doc", ["README.md", "src/telemetry/README.md"])
def test_each_job_file_is_named_in_the_doc(doc: str) -> None:
    text = (REPO / doc).read_text(encoding="utf-8")
    missing = [job for job in JOBS if f"`{job}`" not in text]
    assert not missing, f"{doc} does not name {missing}"


@pytest.mark.parametrize(
    ("doc", "phrase"),
    [
        ("README.md", r"installs the (\w+) scheduled jobs"),
        ("src/telemetry/README.md", r"(\w+) agents, installed by"),
    ],
)
def test_the_doc_counts_the_jobs_right(doc: str, phrase: str) -> None:
    said = re.search(phrase, (REPO / doc).read_text(encoding="utf-8"), re.IGNORECASE)
    assert said, f"{doc} no longer says how many jobs there are"
    assert said[1].lower() == _WORDS.get(len(JOBS), str(len(JOBS)))
