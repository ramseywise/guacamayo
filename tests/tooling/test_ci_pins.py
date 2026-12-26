"""The CI pin check: a commit pin carries its date, and an old one is noticed."""

from __future__ import annotations

import datetime
import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "check_ci_pins", REPO / "src" / "tools" / "check_ci_pins.py"
)
assert _spec and _spec.loader
pins = importlib.util.module_from_spec(_spec)
sys.modules["check_ci_pins"] = pins
_spec.loader.exec_module(pins)

SHA = "fa55d913a6b7b8bc78a54ca6fba81547ebce9243"
TAKEN = datetime.date(2026, 11, 5)


def _workflow(tmp_path: Path, line: str) -> Path:
    (tmp_path / "ci.yml").write_text(f"jobs:\n  ci:\n{line}\n", encoding="utf-8")
    return tmp_path


def _after(days: int) -> datetime.date:
    return TAKEN + datetime.timedelta(days=days)


def test_a_recent_dated_pin_passes(tmp_path: Path) -> None:
    flows = _workflow(tmp_path, f"    uses: o/r/.github/workflows/x.yml@{SHA}  # main, 2026-11-05")
    assert pins.check(flows, _after(pins.WARN_DAYS)) == ([], [])


def test_an_ageing_pin_warns_and_an_old_one_fails(tmp_path: Path) -> None:
    flows = _workflow(tmp_path, f"      - uses: o/action@{SHA}  # v3, 2026-11-05")
    failures, warnings = pins.check(flows, _after(pins.WARN_DAYS + 1))
    assert not failures and "pinned 91 days ago" in warnings[0]
    failures, warnings = pins.check(flows, _after(pins.FAIL_DAYS + 1))
    assert "ci.yml:3" in failures[0] and "pinned 181 days ago" in failures[0] and not warnings


def test_a_pin_without_a_date_fails(tmp_path: Path) -> None:
    flows = _workflow(tmp_path, f"    uses: o/r/.github/workflows/x.yml@{SHA}  # main")
    failures, _ = pins.check(flows, TAKEN)
    assert "has no" in failures[0]


def test_github_owned_tag_pins_and_comments_are_not_checked(tmp_path: Path) -> None:
    lines = "      - uses: actions/checkout@v7\n      - uses: github/codeql-action/init@v4"
    lines += f"\n    # uses: o/r@{SHA}\n      - uses: ./.github/actions/local"
    flows = _workflow(tmp_path, lines)
    assert pins.check(flows, _after(1000)) == ([], [])


def test_a_third_party_action_on_a_tag_fails(tmp_path: Path) -> None:
    flows = _workflow(
        tmp_path,
        "      - uses: astral-sh/setup-uv@v7\n"
        "      - uses: 'dependabot/fetch-metadata@v3'  # v3\n"
        "    uses: o/r/.github/workflows/x.yml@main",
    )
    failures, _ = pins.check(flows, TAKEN)
    assert len(failures) == 3
    assert "ci.yml:3: astral-sh/setup-uv@v7 is a third-party action on a tag" in failures[0]
    assert "dependabot/fetch-metadata@v3" in failures[1]
    assert "o/r/.github/workflows/x.yml@main" in failures[2]


def test_the_repos_own_workflows_pass() -> None:
    failures, _ = pins.check(REPO / ".github" / "workflows", datetime.date(2026, 12, 26))
    assert failures == []


def test_main_exit_codes(tmp_path: Path) -> None:
    flows = _workflow(tmp_path, f"    uses: o/r/.github/workflows/x.yml@{SHA}  # main, 2026-11-05")
    assert pins.main(["--today", "2026-12-24", str(flows)]) == 0
    assert pins.main(["--today", "2027-12-24", str(flows)]) == 1
    assert pins.main([str(tmp_path / "missing")]) == 2


def test_this_repos_pins_are_dated() -> None:
    """Every commit pin in this repo's workflows carries a date (age is CI's to judge)."""
    failures, _ = pins.check(pins.WORKFLOWS, datetime.date(2000, 1, 1))
    assert failures == []
