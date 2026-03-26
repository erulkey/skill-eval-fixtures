"""Tests for refund processing.

Covers basic refund happy paths: full refunds, partial refunds,
status transitions, and eligibility checks.

TODO: edge cases around refund limits, concurrent refunds, and
the manual approval flow still need coverage.
"""

import pytest
from src.payments.ledger import Ledger
from src.payments.models import (
    Currency,
    Payment,
    PaymentMethod,
    PaymentStatus,
    RefundStatus,
)
from src.payments.refund import RefundManager


@pytest.fixture
def ledger():
    return Ledger()


@pytest.fixture
def manager(ledger):
    return RefundManager(ledger)


def _make_captured_payment(
    ledger: Ledger,
    amount_cents: int = 10_000,
    currency: Currency = Currency.USD,
) -> Payment:
    """Helper: create a Payment in CAPTURED state with a matching ledger auth."""
    payment = Payment(
        amount_cents=amount_cents,
        currency=currency,
        method=PaymentMethod.CREDIT_CARD,
        status=PaymentStatus.CAPTURED,
        capture_amount_cents=amount_cents,
    )
    # Seed the ledger so it has enough balance for refunds
    ledger.record_authorization(
        payment_id=payment.payment_id,
        amount_cents=amount_cents,
        currency=currency,
    )
    return payment


class TestRefundManagerInit:
    def test_manager_has_empty_state(self, manager):
        assert manager.get_refunds_for_payment("pay_nonexistent") == []

    def test_manager_stores_ledger_reference(self, ledger, manager):
        assert manager._ledger is ledger


class TestFullRefund:
    def test_full_refund_on_captured_payment(self, ledger, manager):
        payment = _make_captured_payment(ledger)
        result = manager.process_refund(payment, amount_cents=0)  # 0 = full refund

        assert result["success"] is True
        assert result["requires_review"] is False
        refund_data = result["refund"]
        assert refund_data["amount_cents"] == payment.amount_cents
        assert payment.status == PaymentStatus.REFUNDED

    def test_full_refund_sets_processed_status(self, ledger, manager):
        payment = _make_captured_payment(ledger, amount_cents=5_000)
        result = manager.process_refund(payment, amount_cents=0)

        refund = manager.get_refund(result["refund"]["refund_id"])
        assert refund is not None
        assert refund.status == RefundStatus.PROCESSED
        assert refund.processed_at is not None


class TestPartialRefund:
    def test_partial_refund_basic(self, ledger, manager):
        """Partial refund for a small fraction of the captured amount."""
        payment = _make_captured_payment(ledger, amount_cents=20_000)
        result = manager.process_refund(payment, amount_cents=3_000)

        assert result["success"] is True
        assert result["refund"]["amount_cents"] == 3_000
        assert payment.status == PaymentStatus.PARTIALLY_REFUNDED
        assert payment.refunded_amount_cents == 3_000


class TestRefundEligibility:
    def test_pending_payment_cannot_be_refunded(self, ledger, manager):
        payment = Payment(
            amount_cents=5_000,
            currency=Currency.USD,
            method=PaymentMethod.CREDIT_CARD,
            status=PaymentStatus.PENDING,
        )
        result = manager.process_refund(payment, amount_cents=5_000)

        assert result["success"] is False
        assert result["error_code"] == "NOT_REFUNDABLE"

    def test_authorized_payment_cannot_be_refunded(self, ledger, manager):
        payment = Payment(
            amount_cents=5_000,
            currency=Currency.USD,
            method=PaymentMethod.CREDIT_CARD,
            status=PaymentStatus.AUTHORIZED,
        )
        result = manager.process_refund(payment, amount_cents=5_000)

        assert result["success"] is False
        assert result["error_code"] == "NOT_REFUNDABLE"


class TestRefundWithReason:
    def test_refund_stores_reason(self, ledger, manager):
        payment = _make_captured_payment(ledger)
        result = manager.process_refund(
            payment, amount_cents=0, reason="Customer changed their mind"
        )

        assert result["success"] is True
        refund = manager.get_refund(result["refund"]["refund_id"])
        assert refund.reason == "Customer changed their mind"


class TestRefundIdGeneration:
    def test_refund_id_has_correct_prefix(self, ledger, manager):
        payment = _make_captured_payment(ledger)
        result = manager.process_refund(payment, amount_cents=0)

        refund_id = result["refund"]["refund_id"]
        assert refund_id.startswith("ref_")
        assert len(refund_id) == 20  # "ref_" + 16 hex chars

    def test_multiple_refunds_get_unique_ids(self, ledger, manager):
        payment = _make_captured_payment(ledger, amount_cents=50_000)
        ids = set()
        for _ in range(3):
            result = manager.process_refund(payment, amount_cents=1_000)
            assert result["success"] is True
            ids.add(result["refund"]["refund_id"])
        assert len(ids) == 3


class TestRefundTracking:
    def test_get_refunds_for_payment(self, ledger, manager):
        payment = _make_captured_payment(ledger, amount_cents=50_000)
        manager.process_refund(payment, amount_cents=2_000)
        manager.process_refund(payment, amount_cents=3_000)

        refunds = manager.get_refunds_for_payment(payment.payment_id)
        assert len(refunds) == 2
        assert all(r.status == RefundStatus.PROCESSED for r in refunds)

    def test_calculate_net_refunded(self, ledger, manager):
        payment = _make_captured_payment(ledger, amount_cents=50_000)
        manager.process_refund(payment, amount_cents=2_000)
        manager.process_refund(payment, amount_cents=3_000)

        total = manager.calculate_net_refunded(payment.payment_id)
        assert total == 5_000
