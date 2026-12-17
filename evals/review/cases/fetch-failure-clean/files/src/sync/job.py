"""Nightly mirror of CRM contacts."""

from typing import Protocol

import httpx

from sync.upstream import fetch_contacts


class ContactStore(Protocol):
    def ids(self) -> list[str]: ...
    def upsert(self, contact: dict) -> None: ...
    def delete(self, contact_id: str) -> None: ...


def mirror_contacts(client: httpx.Client, store: ContactStore) -> tuple[int, int]:
    """Make the store match the CRM. Returns (upserted, deleted).

    A fetch error propagates before anything is written. An empty CRM empties the store.
    """
    current = {c["id"]: c for c in fetch_contacts(client)}
    for contact in current.values():
        store.upsert(contact)
    gone = set(store.ids()) - set(current)
    for contact_id in gone:
        store.delete(contact_id)
    return len(current), len(gone)
