"""Data models for the payment processing service.

All monetary amounts are stored as integer cents to avoid
floating-point precision issues in financial calculations.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


class PaymentStatus(Enum):
    """Lifecycle states for a payment."""

    PENDING = "pending"
    AUTHORIZED = "authorized"
    CAPTURED = "captured"
    VOIDED = "voided"
    REFUNDED = "refunded"
    PARTIALLY_REFUNDED = "partially_refunded"
    FAILED = "failed"


class RefundStatus(Enum):
    PENDING = "pending"
    APPROVED = "approved"
    PROCESSED = "processed"
    DECLINED = "declined"
    FAILED = "failed"


class Currency(Enum):
    """Supported currencies (ISO 4217)."""

    USD = "USD"
    EUR = "EUR"
    GBP = "GBP"
    JPY = "JPY"
    CAD = "CAD"
    AUD = "AUD"


class PaymentMethod(Enum):
    CREDIT_CARD = "credit_card"
    DEBIT_CARD = "debit_card"
    BANK_TRANSFER = "bank_transfer"
    WALLET = "wallet"


# Minor currency units per major unit -- JPY has no minor unit
CURRENCY_MINOR_UNITS: dict[str, int] = {
    "USD": 100,
    "EUR": 100,
    "GBP": 100,
    "JPY": 1,
    "CAD": 100,
    "AUD": 100,
}


def generate_payment_id() -> str:
    return f"pay_{uuid.uuid4().hex[:16]}"


def generate_refund_id() -> str:
    return f"ref_{uuid.uuid4().hex[:16]}"


@dataclass
class Payment:
    """Represents a payment transaction.

    Amounts are in the smallest currency unit (cents for USD/EUR/GBP,
    yen for JPY). The status field tracks the payment through its
    lifecycle.
    """

    amount_cents: int
    currency: Currency
    method: PaymentMethod
    description: str = ""
    payment_id: str = field(default_factory=generate_payment_id)
    status: PaymentStatus = PaymentStatus.PENDING
    created_at: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    updated_at: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    metadata: dict[str, Any] = field(default_factory=dict)
    refunded_amount_cents: int = 0
    capture_amount_cents: int | None = None
    error_message: str | None = None

    def is_refundable(self) -> bool:
        """Check whether this payment can accept a refund request."""
        refundable_statuses = {
            PaymentStatus.CAPTURED,
            PaymentStatus.PARTIALLY_REFUNDED,
        }
        return self.status in refundable_statuses

    def remaining_refundable_cents(self) -> int:
        """Amount still available to refund, in cents."""
        effective = self.capture_amount_cents or self.amount_cents
        return effective - self.refunded_amount_cents

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a plain dictionary for API responses."""
        return {
            "payment_id": self.payment_id,
            "amount_cents": self.amount_cents,
            "currency": self.currency.value,
            "method": self.method.value,
            "status": self.status.value,
            "description": self.description,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "refunded_amount_cents": self.refunded_amount_cents,
            "capture_amount_cents": self.capture_amount_cents,
            "error_message": self.error_message,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Payment:
        """Deserialize from a dictionary.

        Handles both enum values and raw strings for currency, method,
        and status fields.
        """
        currency = data["currency"]
        if isinstance(currency, str):
            currency = Currency(currency)

        method = data["method"]
        if isinstance(method, str):
            method = PaymentMethod(method)

        status = data.get("status", "pending")
        if isinstance(status, str):
            status = PaymentStatus(status)

        created_at = data.get("created_at")
        if isinstance(created_at, str):
            created_at = datetime.fromisoformat(created_at)
        elif created_at is None:
            created_at = datetime.now(timezone.utc)

        updated_at = data.get("updated_at")
        if isinstance(updated_at, str):
            updated_at = datetime.fromisoformat(updated_at)
        elif updated_at is None:
            updated_at = datetime.now(timezone.utc)

        return cls(
            amount_cents=data["amount_cents"],
            currency=currency,
            method=method,
            description=data.get("description", ""),
            payment_id=data.get("payment_id", generate_payment_id()),
            status=status,
            created_at=created_at,
            updated_at=updated_at,
            metadata=data.get("metadata", {}),
            refunded_amount_cents=data.get("refunded_amount_cents", 0),
            capture_amount_cents=data.get("capture_amount_cents"),
            error_message=data.get("error_message"),
        )


@dataclass
class Refund:
    """Represents a refund against a payment."""

    payment_id: str
    amount_cents: int
    reason: str = ""
    refund_id: str = field(default_factory=generate_refund_id)
    status: RefundStatus = RefundStatus.PENDING
    created_at: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    processed_at: datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "refund_id": self.refund_id,
            "payment_id": self.payment_id,
            "amount_cents": self.amount_cents,
            "reason": self.reason,
            "status": self.status.value,
            "created_at": self.created_at.isoformat(),
            "processed_at": (
                self.processed_at.isoformat() if self.processed_at else None
            ),
        }


@dataclass
class LedgerEntry:
    """A single entry in the transaction ledger.

    Each financial event (authorization, capture, refund) produces one
    ledger entry. The running balance is maintained by the Ledger class.
    """

    entry_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    payment_id: str = ""
    entry_type: str = ""  # "authorization", "capture", "refund", "void"
    amount_cents: int = 0
    balance_after_cents: int = 0
    currency: Currency = Currency.USD
    timestamp: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "entry_id": self.entry_id,
            "payment_id": self.payment_id,
            "entry_type": self.entry_type,
            "amount_cents": self.amount_cents,
            "balance_after_cents": self.balance_after_cents,
            "currency": self.currency.value,
            "timestamp": self.timestamp.isoformat(),
            "description": self.description,
        }
