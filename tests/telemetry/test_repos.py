"""Repo registry: the shipped repos.toml parses, and malformed entries raise."""

from __future__ import annotations

from pathlib import Path

import pytest

from telemetry.repos import load_owner, load_repos, publishable

_ENTRY = 'role = "product"\nvisibility = "public"\npath = "~/x"\nreview = true\n'


def test_shipped_registry_loads() -> None:
    names = [r.name for r in load_repos()]
    assert "guacamayo" in names
    assert len(names) == len(set(names))


def test_path_is_expanded(tmp_path: Path) -> None:
    reg = tmp_path / "repos.toml"
    reg.write_text(f"[repos.x]\n{_ENTRY}")
    (repo,) = load_repos(reg)
    assert repo.path == Path.home() / "x"
    assert not repo.cloned


@pytest.mark.parametrize(
    "body",
    [
        "",  # empty registry
        _ENTRY.replace("review = true\n", ""),  # missing field
        _ENTRY.replace('"product"', '"playground"'),  # unknown role
        _ENTRY.replace('"public"', '"secret"'),  # unknown visibility
        _ENTRY.replace("review = true", 'review = "yes"'),  # non-bool review
    ],
)
def test_malformed_registry_raises(tmp_path: Path, body: str) -> None:
    reg = tmp_path / "repos.toml"
    reg.write_text(f"[repos.x]\n{body}" if body else "")
    with pytest.raises(ValueError, match=r"repos\.toml"):
        load_repos(reg)


def test_publishable_drops_private_repos_only(tmp_path: Path) -> None:
    registry = tmp_path / "repos.toml"
    registry.write_text(
        f"[repos.open]\n{_ENTRY}\n[repos.closed]\n{_ENTRY.replace('public', 'private')}"
    )
    rows = [{"repo": "open"}, {"repo": "closed"}, {"repo": "unregistered"}]
    assert publishable(rows, registry) == [{"repo": "open"}, {"repo": "unregistered"}]


def test_owner_comes_from_the_registry(tmp_path: Path) -> None:
    assert load_owner()  # the shipped registry names one
    registry = tmp_path / "repos.toml"
    registry.write_text('owner = "someone"\n\n[repos.a]\nrole = "product"\n')
    assert load_owner(registry) == "someone"


@pytest.mark.parametrize("body", ["", 'owner = ""\n', "owner = 3\n", '[repos.a]\nowner = "x"\n'])
def test_registry_without_an_owner_raises(tmp_path: Path, body: str) -> None:
    """No default: a guessed account would aim a `gh` write at somebody else's repo."""
    registry = tmp_path / "repos.toml"
    registry.write_text(body)
    with pytest.raises(ValueError, match="owner"):
        load_owner(registry)


def test_no_module_hard_codes_the_owner() -> None:
    """The account is read from repos.toml, never written as a default argument (#190)."""
    src = Path(__file__).resolve().parents[2] / "src" / "telemetry"
    owner = load_owner()
    hits = [
        f"{path.name}:{number}"
        for path in sorted(src.rglob("*.py"))
        for number, line in enumerate(path.read_text().splitlines(), 1)
        if f'"{owner}"' in line or f'f"{owner}/' in line
    ]
    assert hits == []
