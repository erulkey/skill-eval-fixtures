"""Tests for the payment processor.

Covers basic payment lifecycle operations: create, capture, void.
"""

import pytest
from src.payments.ledger import Ledger
from src.payments.models import Currency, PaymentStatus
from src.payments.processor import PaymentProcessor


@pytest.fixture
def ledger():
    return Ledger()


@pytest.fixture
def processor(ledger):
    return PaymentProcessor(ledger=ledger)


class TestCreatePayment:
    def test_create_basic_payment(self, processor):
        result = processor.create_payment(
            amount_cents=5000,
            currency="USD",
            method="credit_card",
            description="Test payment",
        )
        assert result.success is True
        assert result.payment is not None
        assert result.payment.status == PaymentStatus.AUTHORIZED
        assert result.payment.amount_cents == 5000

    def test_create_payment_with_metadata(self, processor):
        result = processor.create_payment(
            amount_cents=9900,
            currency="EUR",
            method="debit_card",
            metadata={"order_id": "ORD-456"},
        )
        assert result.success is True
        assert result.payment.metadata == {"order_id": "ORD-456"}

    def test_create_payment_invalid_currency(self, processor):
        result = processor.create_payment(
            amount_cents=5000,
            currency="FAKE",
            method="credit_card",
        )
        assert result.success is False
        assert result.error_code == "UNSUPPORTED_CURRENCY"

    def test_create_payment_invalid_method(self, processor):
        result = processor.create_payment(
            amount_cents=5000,
            currency="USD",
            method="carrier_pigeon",
        )
        assert result.success is False

    def test_create_payment_records_in_ledger(self, processor, ledger):
        result = processor.create_payment(
            amount_cents=10000,
            currency="USD",
            method="credit_card",
        )
        assert result.success is True
        balance = ledger.get_balance(Currency.USD)
        assert balance == 10000

    def test_create_multiple_payments(self, processor, ledger):
        processor.create_payment(5000, "USD", "credit_card")
        processor.create_payment(3000, "USD", "debit_card")
        processor.create_payment(2000, "EUR", "bank_transfer")

        assert ledger.get_balance(Currency.USD) == 8000
        assert ledger.get_balance(Currency.EUR) == 2000


class TestCapturePayment:
    def test_capture_full_amount(self, processor):
        create = processor.create_payment(5000, "USD", "credit_card")
        pid = create.payment.payment_id

        result = processor.capture_payment(pid)
        assert result.success is True
        assert result.payment.status == PaymentStatus.CAPTURED
        assert result.payment.capture_amount_cents == 5000

    def test_capture_partial_amount(self, processor):
        create = processor.create_payment(10000, "USD", "credit_card")
        pid = create.payment.payment_id

        result = processor.capture_payment(pid, amount_cents=7500)
        assert result.success is True
        assert result.payment.capture_amount_cents == 7500

    def test_capture_nonexistent_payment(self, processor):
        result = processor.capture_payment("pay_does_not_exist")
        assert result.success is False
        assert result.error_code == "PAYMENT_NOT_FOUND"

    def test_capture_already_captured(self, processor):
        create = processor.create_payment(5000, "USD", "credit_card")
        pid = create.payment.payment_id
        processor.capture_payment(pid)

        result = processor.capture_payment(pid)
        assert result.success is False
        assert result.error_code == "INVALID_STATUS"

    def test_capture_over_authorized(self, processor):
        create = processor.create_payment(5000, "USD", "credit_card")
        pid = create.payment.payment_id

        result = processor.capture_payment(pid, amount_cents=6000)
        assert result.success is False


class TestVoidPayment:
    def test_void_authorized_payment(self, processor, ledger):
        create = processor.create_payment(5000, "USD", "credit_card")
        pid = create.payment.payment_id

        result = processor.void_payment(pid)
        assert result.success is True
        assert result.payment.status == PaymentStatus.VOIDED
        assert ledger.get_balance(Currency.USD) == 0

    def test_void_captured_payment(self, processor):
        create = processor.create_payment(5000, "USD", "credit_card")
        pid = create.payment.payment_id
        processor.capture_payment(pid)

        result = processor.void_payment(pid)
        assert result.success is False
        assert result.error_code == "INVALID_STATUS"

    def test_void_nonexistent_payment(self, processor):
        result = processor.void_payment("pay_ghost")
        assert result.success is False


class TestListPayments:
    def test_list_all_payments(self, processor):
        processor.create_payment(5000, "USD", "credit_card")
        processor.create_payment(3000, "EUR", "debit_card")
        processor.create_payment(7000, "USD", "bank_transfer")

        payments = processor.list_payments()
        assert len(payments) == 3

    def test_list_by_status(self, processor):
        r1 = processor.create_payment(5000, "USD", "credit_card")
        r2 = processor.create_payment(3000, "USD", "debit_card")
        processor.capture_payment(r1.payment.payment_id)

        authorized = processor.list_payments(status=PaymentStatus.AUTHORIZED)
        captured = processor.list_payments(status=PaymentStatus.CAPTURED)
        assert len(authorized) == 1
        assert len(captured) == 1

    def test_list_by_currency(self, processor):
        processor.create_payment(5000, "USD", "credit_card")
        processor.create_payment(3000, "EUR", "debit_card")

        usd_payments = processor.list_payments(currency=Currency.USD)
        assert len(usd_payments) == 1
        assert usd_payments[0].currency == Currency.USD

    def test_list_with_limit(self, processor):
        for _ in range(5):
            processor.create_payment(1000, "USD", "credit_card")

        payments = processor.list_payments(limit=3)
        assert len(payments) == 3


class TestGetPayment:
    def test_get_existing_payment(self, processor):
        result = processor.create_payment(5000, "USD", "credit_card")
        pid = result.payment.payment_id

        payment = processor.get_payment(pid)
        assert payment is not None
        assert payment.payment_id == pid

    def test_get_nonexistent_payment(self, processor):
        assert processor.get_payment("pay_nope") is None


class TestDailyLimit:
    def test_payment_under_daily_limit(self, processor):
        result = processor.create_payment(
            amount_cents=100_000, currency="USD", method="credit_card"
        )
        assert result.success is True

    def test_payment_exceeds_daily_limit(self, processor):
        """Authorize several payments to consume most of the daily limit,
        then try one that pushes over."""
        # DAILY_LIMIT_USD_CENTS is $2,000,000 = 200_000_000 cents
        # Per-txn limit is $500,000 = 50_000_000 cents, so we need multiple.
        for _ in range(4):
            r = processor.create_payment(
                amount_cents=49_000_000, currency="USD", method="credit_card"
            )
            assert r.success is True
        # 4 * 49_000_000 = 196_000_000 authorized. Limit is 200_000_000.
        # Next 5_000_000 would push to 201_000_000 -- should be rejected.
        r_over = processor.create_payment(
            amount_cents=5_000_000, currency="USD", method="credit_card"
        )
        assert r_over.success is False
        assert r_over.error_code == "DAILY_LIMIT_EXCEEDED"
