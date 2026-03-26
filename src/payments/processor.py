"""Core payment processing engine.

Orchestrates the payment lifecycle: authorization, capture, void,
and coordinates with the ledger for accounting. The processor is
the main entry point for all payment operations.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from src.payments.ledger import Ledger
from src.payments.models import (
    Currency,
    Payment,
    PaymentMethod,
    PaymentStatus,
)
from src.payments.utils import (
    estimate_usd_equivalent,
    format_amount,
    generate_idempotency_hash,
    sanitize_description,
)
from src.payments.validator import (
    DAILY_LIMIT_USD_CENTS,
    ValidationResult,
    validate_capture_amount,
    validate_payment_request,
)

logger = logging.getLogger(__name__)


@dataclass
class ProcessingResult:
    """Outcome of a payment processing operation."""

    success: bool
    payment: Payment | None = None
    error_code: str | None = None
    error_message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"success": self.success}
        if self.payment:
            result["payment"] = self.payment.to_dict()
        if self.error_code:
            result["error"] = {
                "code": self.error_code,
                "message": self.error_message,
            }
        return result


class PaymentProcessor:
    """Handles payment lifecycle operations.

    All financial mutations are recorded through the ledger for
    auditability. The processor maintains an in-memory store of
    payment objects indexed by payment ID.
    """

    def __init__(self, ledger: Ledger | None = None) -> None:
        self._ledger = ledger or Ledger()
        self._payments: dict[str, Payment] = {}
        self._processing_log: list[dict[str, Any]] = []
        self._daily_totals: dict[str, int] = {}  # date-string -> USD-cents authorized

    @property
    def ledger(self) -> Ledger:
        return self._ledger

    def get_payment(self, payment_id: str) -> Payment | None:
        """Look up a payment by ID."""
        return self._payments.get(payment_id)

    def list_payments(
        self,
        status: PaymentStatus | None = None,
        currency: Currency | None = None,
        limit: int = 100,
    ) -> list[Payment]:
        """List payments with optional filtering.

        Returns up to `limit` payments matching the given criteria,
        ordered by creation time (newest first).
        """
        payments = list(self._payments.values())

        if status is not None:
            payments = [p for p in payments if p.status == status]
        if currency is not None:
            payments = [p for p in payments if p.currency == currency]

        payments.sort(key=lambda p: p.created_at, reverse=True)
        return payments[:limit]

    def create_payment(
        self,
        amount_cents: int,
        currency: str,
        method: str,
        description: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> ProcessingResult:
        """Create and authorize a new payment.

        Validates the request, creates the payment object, records an
        authorization in the ledger, and returns the result.
        """
        validation = validate_payment_request(
            amount_cents=amount_cents,
            currency=currency,
            method=method,
            description=description,
            metadata=metadata,
        )
        if not validation:
            return ProcessingResult(
                success=False,
                error_code=validation.error_code,
                error_message=validation.error_message,
            )

        clean_description = sanitize_description(description)

        try:
            currency_enum = Currency(currency)
            method_enum = PaymentMethod(method)
        except ValueError as exc:
            return ProcessingResult(
                success=False,
                error_code="INVALID_ENUM_VALUE",
                error_message=str(exc),
            )

        # Enforce daily authorization limit (converted to USD equivalent)
        usd_equiv = estimate_usd_equivalent(amount_cents, currency_enum)
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        current_daily = self._daily_totals.get(today, 0)
        if current_daily + usd_equiv > DAILY_LIMIT_USD_CENTS:
            return ProcessingResult(
                success=False,
                error_code="DAILY_LIMIT_EXCEEDED",
                error_message=(
                    f"Daily authorization limit of {DAILY_LIMIT_USD_CENTS} USD cents "
                    f"would be exceeded (current: {current_daily}, requested: {usd_equiv})"
                ),
            )

        payment = Payment(
            amount_cents=amount_cents,
            currency=currency_enum,
            method=method_enum,
            description=clean_description,
            metadata=metadata or {},
        )

        try:
            idem_key = generate_idempotency_hash(
                payment.payment_id, "authorize", amount_cents
            )
            self._ledger.record_authorization(
                payment_id=payment.payment_id,
                amount_cents=amount_cents,
                currency=currency_enum,
                description=f"Auth: {clean_description}",
                idempotency_key=idem_key,
            )
        except Exception as exc:
            payment.status = PaymentStatus.FAILED
            payment.error_message = str(exc)
            self._payments[payment.payment_id] = payment
            self._log_operation("authorize", payment, success=False, error=str(exc))
            return ProcessingResult(
                success=False,
                payment=payment,
                error_code="LEDGER_ERROR",
                error_message=f"Failed to record authorization: {exc}",
            )

        payment.status = PaymentStatus.AUTHORIZED
        payment.updated_at = datetime.now(timezone.utc)
        self._payments[payment.payment_id] = payment
        self._daily_totals[today] = current_daily + usd_equiv
        self._log_operation("authorize", payment, success=True)

        log_msg = "Payment authorized: %s for %s"
        log_args: list[Any] = [payment.payment_id, format_amount(amount_cents, currency_enum)]
        if currency_enum != Currency.USD:
            log_msg += " (~%s USD equivalent)"
            log_args.append(format_amount(usd_equiv, Currency.USD))
        logger.info(log_msg, *log_args)
        return ProcessingResult(success=True, payment=payment)

    def capture_payment(
        self,
        payment_id: str,
        amount_cents: int | None = None,
    ) -> ProcessingResult:
        """Capture an authorized payment.

        If amount_cents is not specified, captures the full authorized
        amount. Partial captures are supported.
        """
        payment = self._payments.get(payment_id)
        if payment is None:
            return ProcessingResult(
                success=False,
                error_code="PAYMENT_NOT_FOUND",
                error_message=f"No payment found with ID '{payment_id}'",
            )

        if payment.status != PaymentStatus.AUTHORIZED:
            return ProcessingResult(
                success=False,
                payment=payment,
                error_code="INVALID_STATUS",
                error_message=f"Cannot capture payment in status '{payment.status.value}'",
            )

        capture_amount = amount_cents if amount_cents is not None else payment.amount_cents

        validation = validate_capture_amount(capture_amount, payment.amount_cents)
        if not validation:
            return ProcessingResult(
                success=False,
                payment=payment,
                error_code=validation.error_code,
                error_message=validation.error_message,
            )

        payment.capture_amount_cents = capture_amount

        try:
            idem_key = generate_idempotency_hash(
                payment_id, "capture", capture_amount
            )
            self._ledger.record_capture(
                payment_id=payment_id,
                amount_cents=capture_amount,
                currency=payment.currency,
                description=f"Capture: {payment.description}",
                idempotency_key=idem_key,
            )
        except Exception as exc:
            self._log_operation("capture", payment, success=False, error=str(exc))
            return ProcessingResult(
                success=False,
                payment=payment,
                error_code="LEDGER_ERROR",
                error_message=f"Failed to record capture: {exc}",
            )

        payment.status = PaymentStatus.CAPTURED
        payment.updated_at = datetime.now(timezone.utc)
        self._log_operation("capture", payment, success=True)

        logger.info(
            "Payment captured: %s for %s",
            payment_id,
            format_amount(capture_amount, payment.currency),
        )
        return ProcessingResult(success=True, payment=payment)

    def void_payment(self, payment_id: str) -> ProcessingResult:
        """Void an authorized payment, releasing the held funds.

        Only authorized (uncaptured) payments can be voided.
        """
        payment = self._payments.get(payment_id)
        if payment is None:
            return ProcessingResult(
                success=False,
                error_code="PAYMENT_NOT_FOUND",
                error_message=f"No payment found with ID '{payment_id}'",
            )

        if payment.status != PaymentStatus.AUTHORIZED:
            return ProcessingResult(
                success=False,
                payment=payment,
                error_code="INVALID_STATUS",
                error_message=f"Cannot void payment in status '{payment.status.value}'",
            )

        try:
            idem_key = generate_idempotency_hash(
                payment_id, "void", payment.amount_cents
            )
            self._ledger.record_void(
                payment_id=payment_id,
                amount_cents=payment.amount_cents,
                currency=payment.currency,
                description=f"Void: {payment.description}",
                idempotency_key=idem_key,
            )
        except Exception as exc:
            self._log_operation("void", payment, success=False, error=str(exc))
            return ProcessingResult(
                success=False,
                payment=payment,
                error_code="LEDGER_ERROR",
                error_message=f"Failed to record void: {exc}",
            )

        payment.status = PaymentStatus.VOIDED
        payment.updated_at = datetime.now(timezone.utc)
        self._log_operation("void", payment, success=True)

        logger.info("Payment voided: %s", payment_id)
        return ProcessingResult(success=True, payment=payment)

    def process_refund(
        self,
        payment_id: str,
        amount_cents: int,
        reason: str = "",
    ) -> ProcessingResult:
        """Process a refund against a captured payment.

        Validates eligibility, records the refund in the ledger, and
        updates the payment status. Returns the updated payment.
        """
        payment = self._payments.get(payment_id)
        if payment is None:
            return ProcessingResult(
                success=False,
                error_code="PAYMENT_NOT_FOUND",
                error_message=f"No payment found with ID '{payment_id}'",
            )

        # Import here to avoid circular dependency at module level
        from src.payments.refund import RefundManager

        manager = RefundManager(self._ledger)
        refund_result = manager.process_refund(payment, amount_cents, reason)

        if refund_result.get("success"):
            self._log_operation("refund", payment, success=True)
            return ProcessingResult(success=True, payment=payment)
        else:
            self._log_operation(
                "refund", payment, success=False,
                error=refund_result.get("error_message", "Unknown refund error"),
            )
            return ProcessingResult(
                success=False,
                payment=payment,
                error_code=refund_result.get("error_code", "REFUND_FAILED"),
                error_message=refund_result.get("error_message"),
            )

    def bulk_capture(self, payment_ids: list[str]) -> dict[str, ProcessingResult]:
        """Capture multiple authorized payments at once.

        Processes each payment independently. A failure on one does
        not prevent the others from being captured. Returns a mapping
        of payment_id to result.
        """
        results: dict[str, ProcessingResult] = {}
        failed_count = 0
        for pid in payment_ids:
            result = self.capture_payment(pid)
            results[pid] = result
            if not result.success:
                failed_count += 1
                logger.warning("Bulk capture: failed to capture %s", pid)

        return results

    def get_processing_log(self) -> list[dict[str, Any]]:
        """Return a copy of the internal processing log."""
        return list(self._processing_log)

    def _log_operation(
        self,
        operation: str,
        payment: Payment,
        success: bool,
        error: str | None = None,
    ) -> None:
        """Append an entry to the internal processing log."""
        entry = {
            "operation": operation,
            "payment_id": payment.payment_id,
            "amount_cents": payment.amount_cents,
            "currency": payment.currency.value,
            "status": payment.status.value,
            "success": success,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        if error:
            entry["error"] = error
        self._processing_log.append(entry)
