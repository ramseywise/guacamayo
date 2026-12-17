import pytest
from fastapi import HTTPException

from files import download


@pytest.fixture
def root(tmp_path, monkeypatch):
    root = (tmp_path / "exports").resolve()
    root.mkdir()
    (root / "a.csv").write_text("ok")
    (tmp_path / "exports-private").mkdir()
    (tmp_path / "exports-private" / "b.csv").write_text("no")
    monkeypatch.setattr(download, "EXPORT_ROOT", root)
    return root


def test_serves_a_file_under_the_root(root):
    assert download.resolve_export("a.csv") == root / "a.csv"


@pytest.mark.parametrize(
    "name", ["../exports-private/b.csv", "/etc/hosts", "missing.csv", ".", "../exports"]
)
def test_everything_else_is_404(root, name):
    with pytest.raises(HTTPException) as caught:
        download.resolve_export(name)
    assert caught.value.status_code == 404
