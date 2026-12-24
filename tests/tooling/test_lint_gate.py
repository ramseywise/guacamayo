"""The complexity gate: old hits pass, new ones fail, and the baseline only shrinks."""

from __future__ import annotations

import ast
import importlib.util
import sys
from collections import Counter
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, REPO / "src" / "tools" / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


gate = _load("lint_gate")

_BRANCHES = "\n".join(f"    if x == {n}:\n        return {n}" for n in range(12))
_COMPLEX = "def {name}(x):\n" + _BRANCHES + "\n    return -1\n"

_SOURCE = """
import functools

X = 1

class Box:
    @functools.cache
    def area(self):
        def inner():
            return 1
        return inner()

if X:
    def guarded():
        return 2
"""


@pytest.mark.parametrize(
    ("needle", "expected"),
    [
        ("X = 1", "<module>"),
        ("@functools.cache", "Box.area"),
        ("def area", "Box.area"),
        ("return 1", "Box.area.inner"),
        ("return 2", "guarded"),
    ],
)
def test_a_hit_is_named_after_the_innermost_function(needle: str, expected: str) -> None:
    line = next(n for n, text in enumerate(_SOURCE.splitlines(), start=1) if needle in text)
    assert gate.enclosing_function(ast.parse(_SOURCE), line) == expected


def test_compare_reports_new_and_stale_separately() -> None:
    baseline = Counter({("a.py", "old", "C901"): 1, ("a.py", "fixed", "C901"): 1})
    current = Counter({("a.py", "old", "C901"): 1, ("a.py", "added", "C901"): 1})
    new, stale = gate.compare(current, baseline)
    assert len(new) == 1 and "added" in new[0]
    assert len(stale) == 1 and "fixed" in stale[0]


@pytest.mark.parametrize(
    ("comment", "ok"),
    [
        ("x = 1  # noqa: F401 — re-exported until callers move", True),
        ("x = 1  # noqa: F401, E501 - both needed here", True),
        ("x = 1  # noqa: F401", False),
        ("x = 1  # noqa", False),
        ("x = 1  # noqa — because", False),
        ("x = 1  # type: ignore[arg-type]  # None is the case under test", True),
        ("x = 1  # type: ignore[arg-type]", False),
        ("x = 1  # type: ignore", False),
        ('x = "# noqa"', True),
        ("x = 1  # an ordinary comment", True),
    ],
)
def test_a_suppression_needs_a_code_and_a_reason(comment: str, ok: bool) -> None:
    assert (gate.unexplained_suppressions(comment + "\n") == []) is ok


def _repo(tmp_path: Path, *functions: str) -> tuple[Path, list[str]]:
    src = tmp_path / "src"
    src.mkdir(exist_ok=True)
    (src / "mod.py").write_text(
        "\n\n".join(_COMPLEX.format(name=name) for name in functions) or "X = 1\n",
        encoding="utf-8",
    )
    return src / "mod.py", ["--root", str(tmp_path), "--baseline", str(tmp_path / "base.json")]


def test_the_gate_fails_on_a_new_complex_function_and_not_on_an_old_one(tmp_path: Path) -> None:
    module, args = _repo(tmp_path, "old")
    assert gate.main([*args, "--init"]) == gate.EXIT_CLEAN
    assert gate.main(args) == gate.EXIT_CLEAN

    # Touching the old function, and moving it down the file, changes nothing.
    module.write_text("import os\n\n\n" + module.read_text(encoding="utf-8"), encoding="utf-8")
    assert gate.main(args) == gate.EXIT_CLEAN

    _repo(tmp_path, "old", "added")
    assert gate.main(args) == gate.EXIT_FINDINGS


def test_a_fixed_function_must_leave_the_baseline(tmp_path: Path, capsys) -> None:
    _, args = _repo(tmp_path, "old", "other")
    gate.main([*args, "--init"])
    _repo(tmp_path, "old")

    assert gate.main(args) == gate.EXIT_FINDINGS
    assert "stale" in capsys.readouterr().out
    assert gate.main([*args, "--prune"]) == gate.EXIT_CLEAN
    assert gate.main(args) == gate.EXIT_CLEAN


def test_prune_never_accepts_a_new_hit(tmp_path: Path) -> None:
    _, args = _repo(tmp_path, "old")
    gate.main([*args, "--init"])
    _repo(tmp_path, "old", "newcomer")
    assert gate.main([*args, "--prune"]) == gate.EXIT_FINDINGS
    assert "newcomer" not in (tmp_path / "base.json").read_text(encoding="utf-8")


def test_init_refuses_to_overwrite_and_a_missing_baseline_is_a_tool_failure(
    tmp_path: Path,
) -> None:
    _, args = _repo(tmp_path, "old")
    assert gate.main(args) == gate.EXIT_FAILED
    gate.main([*args, "--init"])
    assert gate.main([*args, "--init"]) == gate.EXIT_FAILED
    (tmp_path / "base.json").write_text("not json", encoding="utf-8")
    assert gate.main(args) == gate.EXIT_FAILED


def test_an_unexplained_suppression_fails_the_gate(tmp_path: Path) -> None:
    module, args = _repo(tmp_path)
    gate.main([*args, "--init"])
    module.write_text("import os  # noqa: F401\n", encoding="utf-8")
    assert gate.main(args) == gate.EXIT_FINDINGS


def test_this_repo_passes_its_own_gate() -> None:
    assert gate.main([]) == gate.EXIT_CLEAN
