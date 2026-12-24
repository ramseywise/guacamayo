"""Parity matrix and review-unit splitter (`telemetry --parity`, `--review-units`)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from telemetry import parity
from telemetry.parity import NA, NO, YES, Cell
from telemetry.repos import Repo


def _repo(tmp_path: Path, files: dict[str, str], visibility: str = "public") -> Repo:
    """A git repo at `tmp_path/r` with `files` tracked."""
    root = tmp_path / "r"
    root.mkdir()
    for rel, body in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    return Repo(name="r", role="product", visibility=visibility, path=root, review=True)


def test_audit_reads_only_tracked_files(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"README.md": "x"})
    (repo.path / "SECURITY.md").write_text("untracked")

    cells = parity.audit(repo)

    assert cells["security-md"].state == NO


def test_audit_of_a_full_repo(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            ".github/workflows/ci.yml": "steps:\n  - run: uv run ruff check\n  - run: pytest\n",
            ".pre-commit-config.yaml": "repos:\n  - repo: gitleaks\n",
            "uv.lock": "",
            "CLAUDE.md": "one\ntwo\n",
            ".claude/settings.json": '{"permissions": {"deny": ["Bash(sudo:*)"]}, "hooks": {"Stop": []}}',
            ".claude/hooks/guard.sh": "",
            ".claude/hooks/tests/test_guard.sh": "",
            ".claude/skills/a/SKILL.md": "---\nname: a\n---\n",
            ".claude/agents/x.md": "---\nname: x\nmodel: haiku\n---\n",
            "tests/test_a.py": "",
            "evals/run.py": "",
        },
    )

    cells = parity.audit(repo)

    assert cells["ci-tests"] == Cell(YES, ".github/workflows/ci.yml:3")
    assert cells["ci-lint"].state == YES
    assert cells["ci-types"].state == NO
    assert cells["secret-scan"].evidence == ".pre-commit-config.yaml:2"
    assert cells["deny-list"] == Cell(YES, "1 deny rules")
    assert cells["hooks-wired"].state == YES
    assert cells["hook-tests"].state == YES
    assert cells["skill-names"].state == YES
    assert cells["agents-model"].state == YES
    assert cells["claude-md"].evidence == "CLAUDE.md, 2 lines"
    assert cells["evals"].state == YES
    assert cells["license"].state == NO


@pytest.mark.parametrize(
    ("files", "key", "state"),
    [
        ({".env": "K=v"}, "env-untracked", NO),
        ({"web/.env.local": "K=v"}, "env-untracked", NO),
        ({".env.example": "K="}, "env-untracked", YES),
        ({".claude/settings.json": "{not json"}, "settings", NO),
        ({".claude/settings.json": '{"permissions": {"deny": []}}'}, "deny-list", NO),
        ({".claude/skills/a/SKILL.md": "---\nname: b\n---\n"}, "skill-names", NO),
        ({".claude/skills/a/SKILL.md": "no frontmatter"}, "skill-names", NO),
        ({".claude/agents/x.md": "---\nname: x\n---\nmodel: in the body\n"}, "agents-model", NO),
        ({".claude/hooks/guard.sh": ""}, "hook-tests", NO),
        ({"README.md": ""}, "hook-tests", NA),
        ({"README.md": ""}, "agents-model", NA),
        ({"web/lib/a.test.ts": ""}, "tests", YES),
        ({"src/contest.py": ""}, "tests", NO),
    ],
)
def test_single_checks(tmp_path: Path, files: dict[str, str], key: str, state: str) -> None:
    assert parity.audit(_repo(tmp_path, files))[key].state == state


def test_license_is_not_asked_of_a_private_repo(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"README.md": ""}, visibility="private")

    assert parity.audit(repo)["license"].state == NA


def test_uncloned_repo_is_na_not_failing(tmp_path: Path) -> None:
    repo = Repo(
        name="gone", role="product", visibility="public", path=tmp_path / "gone", review=True
    )

    cells = parity.audit(repo)

    assert {c.state for c in cells.values()} == {NA}


def test_unreadable_repo_raises(tmp_path: Path) -> None:
    (tmp_path / "plain").mkdir()
    repo = Repo(
        name="plain", role="product", visibility="public", path=tmp_path / "plain", review=True
    )

    with pytest.raises(RuntimeError, match="git ls-files failed"):
        parity.tracked_files(repo)


def _matrix(**states: dict[str, str]) -> dict[str, dict[str, Cell]]:
    return {
        repo: {c.key: Cell(over.get(c.key, YES), f"{repo}-ev") for c in parity.CHECKS}
        for repo, over in states.items()
    }


def test_gap_needs_one_pass_and_one_fail() -> None:
    matrix = _matrix(a={"ci-lint": NO, "evals": NO}, b={"evals": NO, "license": NA})

    found = parity.gaps(matrix)

    assert [(c.key, p, f) for c, p, f in found] == [("ci-lint", ["b"], ["a"])]


def test_render_names_gaps_and_shared_failures() -> None:
    out = parity.render_matrix(_matrix(a={"ci-lint": NO, "evals": NO}, b={"evals": NO}))

    assert "| CI runs a linter | no | yes |" in out
    assert "  - no: a (a-ev)" in out
    assert "## Failed by every repo\n\n- An evals directory exists" in out


def test_render_says_when_there_is_no_gap() -> None:
    assert "None: no check" in parity.render_matrix(_matrix(a={}, b={}))


# -- units ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "exclude", "expected"),
    [
        ("src/a.py", (), True),
        ("uv.lock", (), False),
        ("docs/img.PNG", (), False),
        ("data/wiki/a.md", ("data/",), False),
        ("data/wiki/a.md", ("data",), False),
        ("database/a.py", ("data",), True),
    ],
)
def test_reviewable(path: str, exclude: tuple[str, ...], expected: bool) -> None:
    assert parity.reviewable(path, exclude) is expected


def _names(units: list[parity.Unit]) -> list[str]:
    return [u.name for u in units]


def test_small_repo_is_one_unit() -> None:
    units = parity.split_units({"a.py": 10, "src/b.py": 10}, 100)

    assert _names(units) == ["(root)"]
    assert units[0].files == ("a.py", "src/b.py")


def test_oversized_folder_splits_and_packs_neighbours() -> None:
    sizes = {"src/a/x.py": 60, "src/b/x.py": 30, "src/c/x.py": 30, "src/d/x.py": 90, "top.py": 10}

    units = parity.split_units(sizes, 100)

    assert _names(units) == ["(root): (files)", "src: a, b", "src/c", "src/d"]


def test_flat_oversized_folder_is_cut_into_parts() -> None:
    units = parity.split_units({f"t/f{i}.py": 40 for i in range(5)}, 100)

    assert _names(units) == ["t [1/3]", "t [2/3]", "t [3/3]"]


def test_single_oversized_file_still_lands_in_a_unit() -> None:
    units = parity.split_units({"big.py": 500, "s.py": 1}, 100)

    assert sorted(f for u in units for f in u.files) == ["big.py", "s.py"]


@pytest.mark.parametrize("limit", [1, 50, 100, 1000])
def test_every_path_is_in_exactly_one_unit(limit: int) -> None:
    sizes = {f"d{i % 3}/s{i % 5}/f{i}.py": (i * 7) % 60 + 1 for i in range(60)} | {"r.py": 5}

    units = parity.split_units(sizes, limit)

    placed = [f for u in units for f in u.files]
    assert sorted(placed) == sorted(sizes)
    assert len({u.name for u in units}) == len(units)


def test_no_files_no_units() -> None:
    assert parity.split_units({}, 100) == []


def test_review_units_reports_what_it_left_out(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"src/a.py": "x", "uv.lock": "", "data/big.md": "x"})

    units, skipped = parity.review_units(repo, exclude=["data/"])

    assert [f for u in units for f in u.files] == ["src/a.py"]
    assert sorted(skipped) == ["data/big.md", "uv.lock"]


def test_write_units_numbers_one_file_list_per_unit(tmp_path: Path) -> None:
    plan: dict[str, dict[str, object]] = {
        "r": {"units": [{"name": "src", "files": ["src/a.py", "src/b.py"], "kb": 3}]}
    }
    parity.write_units(tmp_path, plan)
    assert (tmp_path / "r" / "units" / "01.txt").read_text() == (
        "# src (2 files, 3 KB)\nsrc/a.py\nsrc/b.py\n"
    )
    assert json.loads((tmp_path / "units.json").read_text()) == plan


def test_ci_check_follows_a_make_target(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {".github/workflows/ci.yml": "- run: make gate\n", "Makefile": "gate:\n\teslint .\n"},
    )
    cell = parity.audit(repo)["ci-lint"]
    assert (cell.state, cell.evidence) == (YES, "via Makefile:2")


def test_ci_check_is_unknown_behind_a_reusable_workflow(tmp_path: Path) -> None:
    flow = "jobs:\n  ci:\n    uses: o/r/.github/workflows/python-ci.yml@abc\n"
    repo = _repo(tmp_path, {".github/workflows/ci.yml": flow})
    assert parity.audit(repo)["ci-types"].state == parity.UNKNOWN
