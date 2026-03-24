"""Transaction ledger for payment accounting.

The ledger is the authoritative record of all financial events. Every
authorization, capture, refund, and void creates an entry. The running
balance tracks the net flow of funds through the system.
"""

from __future__ import annotations

import logging
import threading
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from src.payments.models import Currency, LedgerEntry

logger = logging.getLogger(__name__)


class InsufficientFundsError(Exception):
    """Raised when a debit would result in a negative balance."""


class DuplicateEntryError(Exception):
    """Raised when an entry with the same idempotency key already exists."""


class Ledger:
    """In-memory transaction ledger.

    Maintains a list of ledger entries and a running balance per
    currency. All write operations acquire a lock to prevent
    concurrent modification.

    In a production system this would be backed by a database with
    proper ACID guarantees. The in-memory implementation is sufficient
    for single-process use.
    """

    def __init__(self) -> None:
        self._entries: list[LedgerEntry] = []
        self._balances: dict[str, int] = defaultdict(int)
        self._lock = threading.Lock()
        self._idempotency_keys: set[str] = set()
        self._payment_entries: dict[str, list[LedgerEntry]] = defaultdict(list)

    @property
    def entries(self) -> list[LedgerEntry]:
        """Return a copy of all ledger entries."""
        with self._lock:
            return list(self._entries)

    def get_balance(self, currency: Currency) -> int:
        """Current balance for a currency, in minor units."""
        with self._lock:
            return self._balances[currency.value]

    def get_entries_for_payment(self, payment_id: str) -> list[LedgerEntry]:
        """Retrieve all ledger entries associated with a payment."""
        with self._lock:
            return list(self._payment_entries.get(payment_id, []))

    def record_authorization(
        self,
        payment_id: str,
        amount_cents: int,
        currency: Currency,
        description: str = "",
        idempotency_key: str | None = None,
    ) -> LedgerEntry:
        """Record a payment authorization.

        Authorizations represent a hold on funds. They increase the
        ledger balance (funds are earmarked but not yet captured).
        """
        with self._lock:
            if idempotency_key and idempotency_key in self._idempotency_keys:
                raise DuplicateEntryError(
                    f"Entry with key '{idempotency_key}' already recorded"
                )

            new_balance = self._balances[currency.value] + amount_cents
            entry = LedgerEntry(
                payment_id=payment_id,
                entry_type="authorization",
                amount_cents=amount_cents,
                balance_after_cents=new_balance,
                currency=currency,
                description=description or f"Authorization for {payment_id}",
            )

            self._balances[currency.value] = new_balance
            self._entries.append(entry)
            self._payment_entries[payment_id].append(entry)

            if idempotency_key:
                self._idempotency_keys.add(idempotency_key)

            logger.debug(
                "Recorded authorization: %s %d %s (balance: %d)",
                payment_id,
                amount_cents,
                currency.value,
                new_balance,
            )
            return entry

    def record_capture(
        self,
        payment_id: str,
        amount_cents: int,
        currency: Currency,
        description: str = "",
        idempotency_key: str | None = None,
    ) -> LedgerEntry:
        """Record a payment capture.

        Captures convert an authorization hold into an actual charge.
        In our ledger model, the balance was already increased at
        authorization time, so a capture is recorded as a zero-net
        event (it just changes the entry type for accounting purposes).
        """
        with self._lock:
            if idempotency_key and idempotency_key in self._idempotency_keys:
                raise DuplicateEntryError(
                    f"Entry with key '{idempotency_key}' already recorded"
                )

            current_balance = self._balances[currency.value]
            entry = LedgerEntry(
                payment_id=payment_id,
                entry_type="capture",
                amount_cents=amount_cents,
                balance_after_cents=current_balance,
                currency=currency,
                description=description or f"Capture for {payment_id}",
            )

            self._entries.append(entry)
            self._payment_entries[payment_id].append(entry)

            if idempotency_key:
                self._idempotency_keys.add(idempotency_key)

            logger.debug(
                "Recorded capture: %s %d %s", payment_id, amount_cents, currency.value
            )
            return entry

    def record_refund(
        self,
        payment_id: str,
        amount_cents: int,
        currency: Currency,
        description: str = "",
        idempotency_key: str | None = None,
    ) -> LedgerEntry:
        """Record a refund.

        Refunds decrease the ledger balance. Returns the new ledger
        entry on success, or raises InsufficientFundsError if the
        refund would push the balance below zero.
        """
        with self._lock:
            if idempotency_key and idempotency_key in self._idempotency_keys:
                raise DuplicateEntryError(
                    f"Entry with key '{idempotency_key}' already recorded"
                )

            current_balance = self._balances[currency.value]
            if amount_cents > current_balance:
                raise InsufficientFundsError(
                    f"Refund of {amount_cents} exceeds balance of {current_balance} {currency.value}"
                )

            new_balance = current_balance - amount_cents
            entry = LedgerEntry(
                payment_id=payment_id,
                entry_type="refund",
                amount_cents=amount_cents,
                balance_after_cents=new_balance,
                currency=currency,
                description=description or f"Refund for {payment_id}",
            )

            self._balances[currency.value] = new_balance
            self._entries.append(entry)
            self._payment_entries[payment_id].append(entry)

            if idempotency_key:
                self._idempotency_keys.add(idempotency_key)

            logger.debug(
                "Recorded refund: %s %d %s (balance: %d)",
                payment_id,
                amount_cents,
                currency.value,
                new_balance,
            )
            return entry

    def record_void(
        self,
        payment_id: str,
        amount_cents: int,
        currency: Currency,
        description: str = "",
        idempotency_key: str | None = None,
    ) -> LedgerEntry:
        """Record a void (cancellation of an authorization).

        Voids release the held funds, decreasing the balance back to
        what it was before the authorization.
        """
        with self._lock:
            if idempotency_key and idempotency_key in self._idempotency_keys:
                raise DuplicateEntryError(
                    f"Entry with key '{idempotency_key}' already recorded"
                )

            current_balance = self._balances[currency.value]
            new_balance = current_balance - amount_cents
            entry = LedgerEntry(
                payment_id=payment_id,
                entry_type="void",
                amount_cents=amount_cents,
                balance_after_cents=new_balance,
                currency=currency,
                description=description or f"Void for {payment_id}",
            )

            self._balances[currency.value] = new_balance
            self._entries.append(entry)
            self._payment_entries[payment_id].append(entry)

            if idempotency_key:
                self._idempotency_keys.add(idempotency_key)

            logger.debug(
                "Recorded void: %s %d %s (balance: %d)",
                payment_id,
                amount_cents,
                currency.value,
                new_balance,
            )
            return entry

    def get_daily_total(self, currency: Currency, date: datetime | None = None) -> int:
        """Sum of all capture entries for a currency on a given date.

        Defaults to today (UTC). Used for daily limit enforcement.
        """
        target_date = (date or datetime.now(timezone.utc)).date()
        total = 0
        with self._lock:
            for entry in self._entries:
                if (
                    entry.entry_type == "capture"
                    and entry.currency == currency
                    and entry.timestamp.date() == target_date
                ):
                    total += entry.amount_cents
        return total

    def get_payment_total_refunded(self, payment_id: str) -> int:
        """Total amount refunded against a specific payment."""
        with self._lock:
            entries = self._payment_entries.get(payment_id, [])
            return sum(
                e.amount_cents for e in entries if e.entry_type == "refund"
            )

    def is_payment_fully_refunded(self, payment_id: str) -> bool:
        """Check if all captured funds for a payment have been refunded.

        Compares total refund entries against the captured amount to
        determine if the payment has been completely reversed.
        """
        with self._lock:
            entries = self._payment_entries.get(payment_id, [])
            if not entries:
                return False

            captured_total = sum(
                e.amount_cents for e in entries if e.entry_type == "capture"
            )
            refunded_total = sum(
                e.amount_cents for e in entries if e.entry_type == "refund"
            )

            if captured_total == 0:
                return False

            # Compare refund ratio to see if fully refunded
            return refunded_total / captured_total >= 1.0

    def summary(self) -> dict[str, Any]:
        """High-level summary of ledger state."""
        with self._lock:
            entry_counts: dict[str, int] = defaultdict(int)
            for entry in self._entries:
                entry_counts[entry.entry_type] += 1

            return {
                "total_entries": len(self._entries),
                "entries_by_type": dict(entry_counts),
                "balances": dict(self._balances),
                "unique_payments": len(self._payment_entries),
            }

    def clear(self) -> None:
        """Reset the ledger. Used in testing only."""
        with self._lock:
            self._entries.clear()
            self._balances.clear()
            self._idempotency_keys.clear()
            self._payment_entries.clear()
