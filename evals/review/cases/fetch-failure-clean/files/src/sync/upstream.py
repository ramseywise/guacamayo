"""Contacts from the upstream CRM."""

import httpx


def fetch_contacts(client: httpx.Client) -> list[dict]:
    """Return every contact the CRM currently holds.

    Raises httpx.HTTPError if any page fails: a partial list is never returned, because
    the caller deletes whatever is missing from it.
    """
    contacts: list[dict] = []
    url: str | None = "/contacts"
    while url:
        response = client.get(url)
        response.raise_for_status()
        body = response.json()
        contacts.extend(body["items"])
        url = body.get("next")
    return contacts
