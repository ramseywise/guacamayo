import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from billing import pdf, routes, sessions, store

INVOICES = {7: {"id": 7, "customer_id": 1, "number": "INV-7", "total_cents": 1250}}
SESSIONS = {
    "alice": {"customer_id": 1, "email": "alice@example.test"},
    "bob": {"customer_id": 2, "email": "bob@example.test"},
}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(store, "invoice_by_id", INVOICES.get)
    monkeypatch.setattr(store, "lines_for", lambda invoice_id: [("Widget", 1250)])
    monkeypatch.setattr(sessions, "lookup", SESSIONS.get)
    monkeypatch.setattr(pdf, "render", lambda number, lines, total: f"PDF {number}".encode())
    app = FastAPI()
    app.include_router(routes.router)
    return TestClient(app)


def as_user(name):
    return {"Authorization": f"Bearer {name}"}


def test_owner_sees_the_invoice(client):
    assert client.get("/invoices/7", headers=as_user("alice")).json() == {
        "number": "INV-7",
        "total": "12.50",
    }


def test_another_customer_gets_404_for_the_page(client):
    assert client.get("/invoices/7", headers=as_user("bob")).status_code == 404


def test_owner_downloads_the_pdf(client):
    response = client.get("/invoices/7/pdf", headers=as_user("alice"))
    assert response.content == b"PDF INV-7"
    assert response.headers["content-type"] == "application/pdf"


def test_signed_out_caller_gets_401(client):
    assert client.get("/invoices/7/pdf").status_code == 401


def test_another_customer_gets_404_for_the_pdf(client):
    assert client.get("/invoices/7/pdf", headers=as_user("bob")).status_code == 404
