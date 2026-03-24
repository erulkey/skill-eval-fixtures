"""Tests for payment validation logic."""

import pytest
from src.payments.validator import (
    ValidationResult,
    validate_amount,
    validate_capture_amount,
    validate_currency,
    validate_description,
    validate_metadata,
    validate_payment_method,
    validate_payment_request,
)


class TestValidateAmount:
    def test_valid_amount_usd(self):
        result = validate_amount(5000, "USD")
        assert result.is_valid is True

    def test_valid_amount_large(self):
        result = validate_amount(100_000_00, "USD")
        assert result.is_valid is True

    def test_amount_exceeds_limit(self):
        result = validate_amount(999_999_99, "USD")
        assert result.is_valid is False
        assert result.error_code == "AMOUNT_EXCEEDS_LIMIT"

    def test_non_integer_amount(self):
        result = validate_amount(50.5, "USD")  # type: ignore
        assert result.is_valid is False
        assert result.error_code == "INVALID_AMOUNT_TYPE"


class TestValidateCurrency:
    def test_valid_currency_usd(self):
        assert validate_currency("USD").is_valid is True

    def test_valid_currency_eur(self):
        assert validate_currency("EUR").is_valid is True

    def test_valid_currency_jpy(self):
        assert validate_currency("JPY").is_valid is True

    def test_invalid_currency(self):
        result = validate_currency("XYZ")
        assert result.is_valid is False
        assert result.error_code == "UNSUPPORTED_CURRENCY"

    def test_empty_currency(self):
        result = validate_currency("")
        assert result.is_valid is False


class TestValidatePaymentMethod:
    def test_valid_credit_card(self):
        assert validate_payment_method("credit_card").is_valid is True

    def test_valid_bank_transfer(self):
        assert validate_payment_method("bank_transfer").is_valid is True

    def test_invalid_method(self):
        result = validate_payment_method("bitcoin")
        assert result.is_valid is False
        assert result.error_code == "INVALID_METHOD"

    def test_empty_method(self):
        result = validate_payment_method("")
        assert result.is_valid is False


class TestValidateDescription:
    def test_valid_description(self):
        assert validate_description("Order #1234").is_valid is True

    def test_long_description(self):
        result = validate_description("x" * 501)
        assert result.is_valid is False
        assert result.error_code == "DESCRIPTION_TOO_LONG"

    def test_description_with_control_chars(self):
        result = validate_description("test\x00data")
        assert result.is_valid is False


class TestValidateMetadata:
    def test_valid_metadata(self):
        result = validate_metadata({"order_id": "12345", "customer": "test"})
        assert result.is_valid is True

    def test_non_dict_metadata(self):
        result = validate_metadata("not a dict")  # type: ignore
        assert result.is_valid is False

    def test_non_string_keys(self):
        result = validate_metadata({123: "value"})  # type: ignore
        assert result.is_valid is False


class TestValidatePaymentRequest:
    def test_valid_request(self):
        result = validate_payment_request(
            amount_cents=5000,
            currency="USD",
            method="credit_card",
            description="Test payment",
        )
        assert result.is_valid is True

    def test_invalid_currency_in_request(self):
        result = validate_payment_request(
            amount_cents=5000,
            currency="INVALID",
            method="credit_card",
        )
        assert result.is_valid is False

    def test_invalid_method_in_request(self):
        result = validate_payment_request(
            amount_cents=5000,
            currency="USD",
            method="invalid_method",
        )
        assert result.is_valid is False


class TestValidateCaptureAmount:
    def test_full_capture(self):
        result = validate_capture_amount(5000, 5000)
        assert result.is_valid is True

    def test_partial_capture(self):
        result = validate_capture_amount(3000, 5000)
        assert result.is_valid is True

    def test_over_capture(self):
        result = validate_capture_amount(6000, 5000)
        assert result.is_valid is False
        assert result.error_code == "CAPTURE_EXCEEDS_AUTHORIZED"
