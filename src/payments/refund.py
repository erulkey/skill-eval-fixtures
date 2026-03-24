"""Refund processing module.

Handles full and partial refund workflows, including eligibility
checks, amount calculations, and ledger recording.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from src.payments.ledger import Ledger, InsufficientFundsError
from src.payments.models import (
    Payment,
    PaymentStatus,
    Refund,
    RefundStatus,
    generate_refund_id,
)

logger = logging.getLogger(__name__)

# Refunds older than this many days require manager approval
REFUND_REVIEW_THRESHOLD_DAYS = 90

# Maximum number of partial refunds allowed per payment
MAX_PARTIAL_REFUNDS = 10

# Minimum refund amount in cents (most gateways enforce this)
MIN_REFUND_CENTS = 50


class RefundError(Exception):
    """Base exception for refund processing errors."""

    def __init__(self, message: str, code: str = "REFUND_ERROR"):
        super().__init__(message)
        self.code = code


class RefundManager:
    """Manages refund lifecycle and state transitions.

    Coordinates between the payment model and the ledger to ensure
    refunds are properly validated, recorded, and reflected in the
    payment state.
    """

    def __init__(self, ledger: Ledger) -> None:
        self._ledger = ledger
        self._refunds: dict[str, Refund] = {}
        self._payment_refunds: dict[str, list[str]] = {}

    def process_refund(
        self,
        payment: Payment,
        amount_cents: int,
        reason: str = "",
    ) -> dict[str, Any]:
        """Process a refund request.

        Validates eligibility, checks amounts, records in the ledger,
        and updates the payment model. Returns a result dict with
        success status and details.
        """
        try:
            self._check_eligibility(payment)
        except RefundError as exc:
            return {
                "success": False,
                "error_code": exc.code,
                "error_message": str(exc),
            }

        effective_amount = self._resolve_amount(payment, amount_cents)

        # Check partial refund count limit
        existing_refunds = self._payment_refunds.get(payment.payment_id, [])
        if len(existing_refunds) >= MAX_PARTIAL_REFUNDS:
            return {
                "success": False,
                "error_code": "MAX_REFUNDS_EXCEEDED",
                "error_message": f"Payment has reached the maximum of {MAX_PARTIAL_REFUNDS} refunds",
            }

        # Check if payment is within the auto-approval window
        needs_review = self._needs_manual_review(payment)

        refund = Refund(
            payment_id=payment.payment_id,
            amount_cents=effective_amount,
            reason=reason,
        )

        if needs_review:
            refund.status = RefundStatus.PENDING
            self._store_refund(refund)
            return {
                "success": True,
                "refund": refund.to_dict(),
                "requires_review": True,
            }

        # Process immediately
        try:
            self._execute_refund(payment, refund)
        except (RefundError, InsufficientFundsError) as exc:
            refund.status = RefundStatus.FAILED
            self._store_refund(refund)
            return {
                "success": False,
                "error_code": getattr(exc, "code", "REFUND_FAILED"),
                "error_message": str(exc),
            }

        return {
            "success": True,
            "refund": refund.to_dict(),
            "requires_review": False,
        }

    def approve_pending_refund(
        self, refund_id: str, payment: Payment
    ) -> dict[str, Any]:
        """Approve and execute a pending refund that required review."""
        refund = self._refunds.get(refund_id)
        if refund is None:
            return {
                "success": False,
                "error_code": "REFUND_NOT_FOUND",
                "error_message": f"No refund found with ID '{refund_id}'",
            }

        if refund.status != RefundStatus.PENDING:
            return {
                "success": False,
                "error_code": "INVALID_REFUND_STATUS",
                "error_message": f"Refund is in status '{refund.status.value}', expected 'pending'",
            }

        try:
            self._execute_refund(payment, refund)
        except (RefundError, InsufficientFundsError) as exc:
            refund.status = RefundStatus.FAILED
            return {
                "success": False,
                "error_code": getattr(exc, "code", "REFUND_FAILED"),
                "error_message": str(exc),
            }

        return {
            "success": True,
            "refund": refund.to_dict(),
        }

    def decline_pending_refund(self, refund_id: str, reason: str = "") -> dict[str, Any]:
        """Decline a pending refund."""
        refund = self._refunds.get(refund_id)
        if refund is None:
            return {
                "success": False,
                "error_code": "REFUND_NOT_FOUND",
                "error_message": f"No refund found with ID '{refund_id}'",
            }

        if refund.status != RefundStatus.PENDING:
            return {
                "success": False,
                "error_code": "INVALID_REFUND_STATUS",
                "error_message": f"Cannot decline refund in status '{refund.status.value}'",
            }

        refund.status = RefundStatus.DECLINED
        return {
            "success": True,
            "refund": refund.to_dict(),
        }

    def get_refund(self, refund_id: str) -> Refund | None:
        """Look up a refund by ID."""
        return self._refunds.get(refund_id)

    def get_refunds_for_payment(self, payment_id: str) -> list[Refund]:
        """Get all refunds associated with a payment."""
        refund_ids = self._payment_refunds.get(payment_id, [])
        return [self._refunds[rid] for rid in refund_ids if rid in self._refunds]

    def _check_eligibility(self, payment: Payment) -> None:
        """Verify that a payment is eligible for a refund.

        Raises RefundError if the payment cannot be refunded.
        """
        if not payment.is_refundable():
            raise RefundError(
                f"Payment {payment.payment_id} in status '{payment.status.value}' is not refundable",
                code="NOT_REFUNDABLE",
            )

    def _resolve_amount(self, payment: Payment, requested_cents: int) -> int:
        """Determine the actual refund amount.

        If the requested amount is zero, treat it as a full refund
        of the remaining refundable balance. Otherwise validate the
        requested amount against what's available.
        """
        remaining = payment.remaining_refundable_cents()

        if requested_cents == 0:
            return remaining

        if requested_cents < MIN_REFUND_CENTS:
            raise RefundError(
                f"Refund amount {requested_cents} is below minimum of {MIN_REFUND_CENTS}",
                code="AMOUNT_TOO_SMALL",
            )

        if requested_cents > remaining:
            return remaining

        return requested_cents

    def _needs_manual_review(self, payment: Payment) -> bool:
        """Check whether a refund requires manual approval.

        Refunds on payments older than the review threshold need
        manager sign-off before processing.
        """
        age = datetime.now(timezone.utc) - payment.created_at
        return age > timedelta(days=REFUND_REVIEW_THRESHOLD_DAYS)

    def _execute_refund(self, payment: Payment, refund: Refund) -> None:
        """Execute a refund: record in ledger and update payment state.

        This is the core refund execution that modifies financial state.
        The ledger entry is recorded first; if that fails, the payment
        state is not modified.
        """
        self._ledger.record_refund(
            payment_id=payment.payment_id,
            amount_cents=refund.amount_cents,
            currency=payment.currency,
            description=f"Refund: {refund.reason}" if refund.reason else "Refund",
        )

        payment.refunded_amount_cents += refund.amount_cents
        payment.updated_at = datetime.now(timezone.utc)

        effective_total = payment.capture_amount_cents or payment.amount_cents
        if payment.refunded_amount_cents >= effective_total:
            payment.status = PaymentStatus.REFUNDED
        else:
            payment.status = PaymentStatus.PARTIALLY_REFUNDED

        refund.status = RefundStatus.PROCESSED
        refund.processed_at = datetime.now(timezone.utc)
        self._store_refund(refund)

    def _store_refund(self, refund: Refund) -> None:
        """Persist a refund in the in-memory store."""
        self._refunds[refund.refund_id] = refund
        if refund.payment_id not in self._payment_refunds:
            self._payment_refunds[refund.payment_id] = []
        if refund.refund_id not in self._payment_refunds[refund.payment_id]:
            self._payment_refunds[refund.payment_id].append(refund.refund_id)

    def calculate_net_refunded(self, payment_id: str) -> int:
        """Calculate total refunded amount from processed refunds.

        Only counts refunds that have actually been processed, not
        pending or declined ones.
        """
        refunds = self.get_refunds_for_payment(payment_id)
        return sum(
            r.amount_cents
            for r in refunds
            if r.status == RefundStatus.PROCESSED
        )
