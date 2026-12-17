"""Wallet withdrawals. Several API workers run this against one database."""

from typing import Protocol


class WalletDb(Protocol):
    async def fetch_balance(self, account_id: str) -> int: ...
    async def set_balance(self, account_id: str, cents: int) -> None: ...
    async def add_entry(self, account_id: str, cents: int, reason: str) -> None: ...


class InsufficientFunds(Exception):
    pass


class WalletService:
    def __init__(self, db: WalletDb) -> None:
        self._db = db

    async def withdraw(self, account_id: str, cents: int) -> int:
        """Take ``cents`` from the account and return the new balance."""
        if cents <= 0:
            raise ValueError("cents must be positive")
        balance = await self._db.fetch_balance(account_id)
        if balance < cents:
            raise InsufficientFunds(account_id)
        new_balance = balance - cents
        await self._db.set_balance(account_id, new_balance)
        await self._db.add_entry(account_id, -cents, "withdrawal")
        return new_balance
