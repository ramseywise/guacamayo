import pytest

from accounts.reset import TTL_SECONDS, InvalidToken, Resets


class MemoryStore:
    def __init__(self):
        self.rows = {}

    def put(self, digest, pending):
        self.rows[digest] = pending

    def find(self, digest):
        return self.rows.get(digest)

    def take(self, digest):
        return self.rows.pop(digest, None)


class MemoryPasswords:
    def __init__(self):
        self.by_user = {}

    def set(self, user_id, new_password):
        self.by_user[user_id] = new_password


class Clock:
    def __init__(self):
        self.now = 1_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def world():
    store, passwords, clock = MemoryStore(), MemoryPasswords(), Clock()
    return Resets(store, passwords, clock), store, passwords, clock


def test_a_token_sets_the_password_of_its_user(world):
    resets, _, passwords, _ = world
    token = resets.issue(user_id=7)
    assert resets.still_valid(token)
    assert resets.redeem(token, "correct horse") == 7
    assert passwords.by_user == {7: "correct horse"}


def test_the_token_itself_is_not_stored(world):
    resets, store, _, _ = world
    token = resets.issue(user_id=7)
    assert token not in store.rows
    assert all(token not in digest for digest in store.rows)


def test_an_unknown_token_is_refused(world):
    resets, _, passwords, _ = world
    resets.issue(user_id=7)
    assert not resets.still_valid("not-a-token")
    with pytest.raises(InvalidToken):
        resets.redeem("not-a-token", "x")
    assert passwords.by_user == {}


def test_a_token_expires(world):
    resets, _, passwords, clock = world
    token = resets.issue(user_id=7)
    clock.now += TTL_SECONDS
    assert not resets.still_valid(token)
    with pytest.raises(InvalidToken):
        resets.redeem(token, "x")
    assert passwords.by_user == {}


def test_a_token_works_once(world):
    resets, store, passwords, _ = world
    token = resets.issue(user_id=7)
    resets.redeem(token, "correct horse")
    assert not resets.still_valid(token)
    with pytest.raises(InvalidToken):
        resets.redeem(token, "attacker's choice")
    assert passwords.by_user == {7: "correct horse"}
    assert store.rows == {}


def test_looking_at_the_form_does_not_use_the_token(world):
    resets, _, _, _ = world
    token = resets.issue(user_id=7)
    assert resets.still_valid(token)
    assert resets.still_valid(token)
    assert resets.redeem(token, "correct horse") == 7
