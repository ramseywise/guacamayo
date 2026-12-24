"""Customer-facing invoice endpoints."""

from fastapi import APIRouter, Depends, HTTPException, Response

from billing import service
from billing.auth import Customer, current_customer

router = APIRouter(prefix="/invoices")


@router.get("/{invoice_id}")
def invoice_page(invoice_id: int, customer: Customer = Depends(current_customer)) -> dict:
    try:
        invoice = service.load_for(invoice_id, customer.id)
    except service.NotFound:
        raise HTTPException(status_code=404) from None
    return service.summary(invoice)


@router.get("/{invoice_id}/pdf")
def invoice_pdf(invoice_id: int, customer: Customer = Depends(current_customer)) -> Response:
    try:
        body = service.render_pdf(invoice_id, customer.id)
    except service.NotFound:
        raise HTTPException(status_code=404) from None
    return Response(content=body, media_type="application/pdf")
