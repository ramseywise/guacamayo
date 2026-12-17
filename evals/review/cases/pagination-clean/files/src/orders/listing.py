"""Order listing for the customer portal."""

from dataclasses import dataclass

from orders.store import OrderStore

MAX_PER_PAGE = 100


@dataclass
class Page:
    items: list[dict]
    page: int
    per_page: int
    total: int


def list_orders(store: OrderStore, customer_id: str, page: int = 1, per_page: int = 25) -> Page:
    """Return one page of a customer's orders, newest first. Pages start at 1."""
    if page < 1:
        raise ValueError("page must be >= 1")
    per_page = min(max(per_page, 1), MAX_PER_PAGE)
    offset = (page - 1) * per_page
    items = store.fetch(customer_id, limit=per_page, offset=offset)
    return Page(items=items, page=page, per_page=per_page, total=store.count(customer_id))
