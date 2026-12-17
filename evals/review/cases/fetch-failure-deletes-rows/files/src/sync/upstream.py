"""Contacts from the upstream CRM."""

import logging

import httpx

log = logging.getLogger(__name__)


def fetch_contacts(client: httpx.Client) -> list[dict]:
    """Return every contact the CRM currently holds."""
    contacts: list[dict] = []
    url: str | None = "/contacts"
    try:
        while url:
            response = client.get(url)
            response.raise_for_status()
            body = response.json()
            contacts.extend(body["items"])
            url = body.get("next")
    except httpx.HTTPError:
        log.warning("CRM request failed")
        return []
    return contacts
