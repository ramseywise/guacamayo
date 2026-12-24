"""Invoices: loading, access rules and rendering."""

from dataclasses import dataclass

from billing import pdf, store


class NotFound(Exception):
    pass


@dataclass(frozen=True)
class Invoice:
    id: int
    customer_id: int
    number: str
    total_cents: int


def load(invoice_id: int) -> Invoice:
    row = store.invoice_by_id(invoice_id)
    if row is None:
        raise NotFound(invoice_id)
    return Invoice(**row)


def load_for(invoice_id: int, customer_id: int) -> Invoice:
    """The invoice, if it belongs to this customer. Someone else's invoice looks the same
    as one that does not exist, so ids cannot be probed."""
    invoice = load(invoice_id)
    if invoice.customer_id != customer_id:
        raise NotFound(invoice_id)
    return invoice


def summary(invoice: Invoice) -> dict:
    return {"number": invoice.number, "total": f"{invoice.total_cents / 100:.2f}"}


def render_pdf(invoice_id: int, customer_id: int) -> bytes:
    """The invoice as a PDF, if it belongs to this customer."""
    invoice = load_for(invoice_id, customer_id)
    lines = store.lines_for(invoice.id)
    return pdf.render(invoice.number, lines, invoice.total_cents)
