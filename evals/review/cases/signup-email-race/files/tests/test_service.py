import pytest

from signup import db, service


@pytest.fixture
def accounts(monkeypatch):
    table = {}

    def insert(email, password_hash):
        table[email] = len(table) + 1
        return table[email]

    monkeypatch.setattr(db, "account_id_for", table.get)
    monkeypatch.setattr(db, "insert_account", insert)
    return table


def test_register_creates_the_account(accounts):
    assert service.register("ana@example.test", "hash") == 1
    assert accounts == {"ana@example.test": 1}


def test_the_address_is_normalised(accounts):
    service.register("  Ana@Example.test ", "hash")
    assert list(accounts) == ["ana@example.test"]


def test_a_taken_address_is_refused(accounts):
    service.register("ana@example.test", "hash")
    with pytest.raises(service.EmailTaken):
        service.register("ANA@example.test", "other")
    assert len(accounts) == 1
