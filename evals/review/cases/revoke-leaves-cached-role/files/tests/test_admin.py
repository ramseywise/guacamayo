import pytest

from access import admin, audit, db, roles


@pytest.fixture(autouse=True)
def store(monkeypatch):
    held: dict[int, set[str]] = {}
    events: list[tuple] = []
    monkeypatch.setattr(db, "role_names", lambda user_id: sorted(held.get(user_id, set())))
    monkeypatch.setattr(db, "add_role", lambda user_id, role: held.setdefault(user_id, set()).add(role))
    monkeypatch.setattr(db, "remove_role", lambda user_id, role: held[user_id].discard(role))
    monkeypatch.setattr(audit, "record", lambda kind, **fields: events.append((kind, fields)))
    roles._cache.clear()
    return held, events


def test_a_granted_role_applies_on_the_next_read():
    assert not roles.has_role(5, "editor")
    admin.grant_role(5, "editor", by=1)
    assert roles.has_role(5, "editor")


def test_revoke_removes_the_role_and_is_audited(store):
    held, events = store
    admin.grant_role(5, "admin", by=1)
    admin.revoke_role(5, "admin", by=1)
    assert held[5] == set()
    assert events[-1] == ("revoke", {"user_id": 5, "role": "admin", "by": 1})


def test_an_unknown_role_is_refused():
    with pytest.raises(admin.UnknownRole):
        admin.grant_role(5, "owner", by=1)
