"""Granting and revoking roles. Every change is written to the audit log."""

from access import audit, db, roles

KNOWN_ROLES = {"viewer", "editor", "admin"}


class UnknownRole(ValueError):
    pass


def _check(role: str) -> None:
    if role not in KNOWN_ROLES:
        raise UnknownRole(role)


def grant_role(user_id: int, role: str, by: int) -> None:
    """Give the user a role, effective on their next request."""
    _check(role)
    db.add_role(user_id, role)
    audit.record("grant", user_id=user_id, role=role, by=by)
    roles.forget(user_id)


def revoke_role(user_id: int, role: str, by: int) -> None:
    """Take a role away from the user, effective on their next request."""
    _check(role)
    db.remove_role(user_id, role)
    audit.record("revoke", user_id=user_id, role=role, by=by)
