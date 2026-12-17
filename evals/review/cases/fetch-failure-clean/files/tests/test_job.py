import httpx
import pytest

from sync.job import mirror_contacts


class FakeStore:
    def __init__(self, ids):
        self.rows = {i: {"id": i} for i in ids}

    def ids(self):
        return list(self.rows)

    def upsert(self, contact):
        self.rows[contact["id"]] = contact

    def delete(self, contact_id):
        del self.rows[contact_id]


def client_for(pages):
    def handle(request):
        status, body = pages[str(request.url.raw_path, "ascii")]
        return httpx.Response(status, json=body)

    return httpx.Client(transport=httpx.MockTransport(handle), base_url="https://crm.test")


def test_store_matches_all_pages():
    store = FakeStore(["1", "old"])
    pages = {
        "/contacts": (200, {"items": [{"id": "1"}], "next": "/contacts?p=2"}),
        "/contacts?p=2": (200, {"items": [{"id": "2"}]}),
    }
    assert mirror_contacts(client_for(pages), store) == (2, 1)
    assert set(store.ids()) == {"1", "2"}


def test_failure_on_a_later_page_changes_nothing():
    store = FakeStore(["1", "old"])
    pages = {
        "/contacts": (200, {"items": [{"id": "1"}], "next": "/contacts?p=2"}),
        "/contacts?p=2": (503, {}),
    }
    with pytest.raises(httpx.HTTPStatusError):
        mirror_contacts(client_for(pages), store)
    assert set(store.ids()) == {"1", "old"}
