"""Tests for payment data models."""

import pytest
from src.payments.models import (
    Currency,
    LedgerEntry,
    Payment,
    PaymentMethod,
    PaymentStatus,
    Refund,
    RefundStatus,
    generate_payment_id,
    generate_refund_id,
)


class TestPaymentModel:
    def test_create_payment_defaults(self):
        payment = Payment(
            amount_cents=5000,
            currency=Currency.USD,
            method=PaymentMethod.CREDIT_CARD,
        )
        assert payment.amount_cents == 5000
        assert payment.currency == Currency.USD
        assert payment.method == PaymentMethod.CREDIT_CARD
        assert payment.status == PaymentStatus.PENDING
        assert payment.payment_id.startswith("pay_")
        assert payment.refunded_amount_cents == 0
        assert payment.capture_amount_cents is None
        assert payment.error_message is None

    def test_create_payment_with_description(self):
        payment = Payment(
            amount_cents=12000,
            currency=Currency.EUR,
            method=PaymentMethod.BANK_TRANSFER,
            description="Monthly subscription",
        )
        assert payment.description == "Monthly subscription"

    def test_payment_to_dict(self):
        payment = Payment(
            amount_cents=9900,
            currency=Currency.GBP,
            method=PaymentMethod.DEBIT_CARD,
            description="Order #1234",
        )
        d = payment.to_dict()
        assert d["amount_cents"] == 9900
        assert d["currency"] == "GBP"
        assert d["method"] == "debit_card"
        assert d["status"] == "pending"
        assert d["description"] == "Order #1234"
        assert "payment_id" in d
        assert "created_at" in d

    def test_payment_from_dict(self):
        data = {
            "amount_cents": 1500,
            "currency": "USD",
            "method": "credit_card",
            "description": "Test payment",
        }
        payment = Payment.from_dict(data)
        assert payment.amount_cents == 1500
        assert payment.currency == Currency.USD
        assert payment.method == PaymentMethod.CREDIT_CARD

    def test_payment_from_dict_with_enum_values(self):
        data = {
            "amount_cents": 2500,
            "currency": Currency.EUR,
            "method": PaymentMethod.WALLET,
        }
        payment = Payment.from_dict(data)
        assert payment.currency == Currency.EUR
        assert payment.method == PaymentMethod.WALLET

    def test_payment_is_refundable_captured(self):
        payment = Payment(
            amount_cents=5000,
            currency=Currency.USD,
            method=PaymentMethod.CREDIT_CARD,
            status=PaymentStatus.CAPTURED,
        )
        assert payment.is_refundable() is True

    def test_payment_is_refundable_pending(self):
        payment = Payment(
            amount_cents=5000,
            currency=Currency.USD,
            method=PaymentMethod.CREDIT_CARD,
            status=PaymentStatus.PENDING,
        )
        assert payment.is_refundable() is False

    def test_remaining_refundable_no_refunds(self):
        payment = Payment(
            amount_cents=10000,
            currency=Currency.USD,
            method=PaymentMethod.CREDIT_CARD,
        )
        assert payment.remaining_refundable_cents() == 10000

    def test_remaining_refundable_partial_refund(self):
        payment = Payment(
            amount_cents=10000,
            currency=Currency.USD,
            method=PaymentMethod.CREDIT_CARD,
            refunded_amount_cents=3000,
        )
        assert payment.remaining_refundable_cents() == 7000


class TestRefundModel:
    def test_create_refund(self):
        refund = Refund(
            payment_id="pay_abc123",
            amount_cents=2500,
            reason="Customer request",
        )
        assert refund.payment_id == "pay_abc123"
        assert refund.amount_cents == 2500
        assert refund.status == RefundStatus.PENDING
        assert refund.refund_id.startswith("ref_")
        assert refund.processed_at is None

    def test_refund_to_dict(self):
        refund = Refund(
            payment_id="pay_xyz789",
            amount_cents=1000,
        )
        d = refund.to_dict()
        assert d["payment_id"] == "pay_xyz789"
        assert d["amount_cents"] == 1000
        assert d["status"] == "pending"
        assert d["processed_at"] is None


class TestLedgerEntry:
    def test_create_ledger_entry(self):
        entry = LedgerEntry(
            payment_id="pay_test001",
            entry_type="authorization",
            amount_cents=5000,
            balance_after_cents=5000,
            currency=Currency.USD,
        )
        assert entry.payment_id == "pay_test001"
        assert entry.entry_type == "authorization"
        assert entry.amount_cents == 5000

    def test_ledger_entry_to_dict(self):
        entry = LedgerEntry(
            payment_id="pay_test002",
            entry_type="capture",
            amount_cents=3000,
            balance_after_cents=8000,
            currency=Currency.EUR,
        )
        d = entry.to_dict()
        assert d["entry_type"] == "capture"
        assert d["currency"] == "EUR"
        assert d["balance_after_cents"] == 8000


class TestIdGeneration:
    def test_payment_id_format(self):
        pid = generate_payment_id()
        assert pid.startswith("pay_")
        assert len(pid) == 20  # "pay_" + 16 hex chars

    def test_refund_id_format(self):
        rid = generate_refund_id()
        assert rid.startswith("ref_")
        assert len(rid) == 20

    def test_payment_ids_unique(self):
        ids = {generate_payment_id() for _ in range(100)}
        assert len(ids) == 100

    def test_refund_ids_unique(self):
        ids = {generate_refund_id() for _ in range(100)}
        assert len(ids) == 100
