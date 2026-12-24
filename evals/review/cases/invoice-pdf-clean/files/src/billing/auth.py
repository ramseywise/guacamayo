"""Who is calling."""

from dataclasses import dataclass

from fastapi import Header, HTTPException

from billing import sessions


@dataclass(frozen=True)
class Customer:
    id: int
    email: str


def current_customer(authorization: str = Header(default="")) -> Customer:
    """The signed-in customer, or 401. Says who is calling, not what they may see."""
    scheme, _, token = authorization.partition(" ")
    record = sessions.lookup(token) if scheme == "Bearer" and token else None
    if record is None:
        raise HTTPException(status_code=401)
    return Customer(id=record["customer_id"], email=record["email"])
