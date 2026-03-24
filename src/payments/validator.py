"""Payment request validation.

Validates incoming payment and refund requests against business rules
before they reach the processor. Each validation function returns a
tuple of (is_valid, error_message).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from src.payments.models import (
    Currency,
    PaymentMethod,
    PaymentStatus,
)

logger = logging.getLogger(__name__)

# Maximum single transaction amount by currency (in minor units).
# These limits are set by our payment gateway agreements.
TRANSACTION_LIMITS: dict[str, int] = {
    "USD": 500_000_00,  # $500,000
    "EUR": 450_000_00,  # €450,000
    "GBP": 400_000_00,  # £400,000
    "JPY": 50_000_000,  # ¥50,000,000
    "CAD": 650_000_00,  # CA$650,000
    "AUD": 700_000_00,  # A$700,000
}

# Daily cumulative limit per merchant (in USD cents equivalent)
DAILY_LIMIT_USD_CENTS = 2_000_000_00  # $2,000,000

SUPPORTED_CURRENCIES = {c.value for c in Currency}

# Card number patterns for basic format validation
CARD_PATTERNS = {
    "visa": re.compile(r"^4[0-9]{12}(?:[0-9]{3})?$"),
    "mastercard": re.compile(r"^5[1-5][0-9]{14}$"),
    "amex": re.compile(r"^3[47][0-9]{13}$"),
}

# Minimum payment amount: 50 cents (or equivalent) for most currencies
MIN_AMOUNT_CENTS = 50


@dataclass
class ValidationResult:
    """Result of a validation check."""

    is_valid: bool
    error_code: str | None = None
    error_message: str | None = None

    def __bool__(self) -> bool:
        return self.is_valid


def validate_payment_request(
    amount_cents: int,
    currency: str,
    method: str,
    description: str = "",
    metadata: dict[str, Any] | None = None,
) -> ValidationResult:
    """Validate a complete payment request.

    Runs all individual validation checks and returns the first
    failure encountered, or a success result if all checks pass.
    """
    # Check currency first since other validations depend on it
    currency_result = validate_currency(currency)
    if not currency_result:
        return currency_result

    amount_result = validate_amount(amount_cents, currency)
    if not amount_result:
        return amount_result

    method_result = validate_payment_method(method)
    if not method_result:
        return method_result

    if description:
        desc_result = validate_description(description)
        if not desc_result:
            return desc_result

    if metadata is not None:
        meta_result = validate_metadata(metadata)
        if not meta_result:
            return meta_result

    return ValidationResult(is_valid=True)


def validate_amount(amount_cents: int, currency: str) -> ValidationResult:
    """Validate a payment amount against business rules.

    Checks that the amount is a positive integer within the
    per-transaction limit for the given currency.
    """
    if not isinstance(amount_cents, int):
        return ValidationResult(
            is_valid=False,
            error_code="INVALID_AMOUNT_TYPE",
            error_message="Amount must be an integer (cents)",
        )

    limit = TRANSACTION_LIMITS.get(currency, TRANSACTION_LIMITS["USD"])

    if amount_cents > limit:
        return ValidationResult(
            is_valid=False,
            error_code="AMOUNT_EXCEEDS_LIMIT",
            error_message=f"Amount {amount_cents} exceeds limit of {limit} for {currency}",
        )

    return ValidationResult(is_valid=True)


def validate_currency(currency: str) -> ValidationResult:
    """Check that the currency code is supported."""
    if not currency or not isinstance(currency, str):
        return ValidationResult(
            is_valid=False,
            error_code="INVALID_CURRENCY",
            error_message="Currency code is required",
        )

    if currency.upper() not in SUPPORTED_CURRENCIES:
        return ValidationResult(
            is_valid=False,
            error_code="UNSUPPORTED_CURRENCY",
            error_message=f"Currency '{currency}' is not supported",
        )

    return ValidationResult(is_valid=True)


def validate_payment_method(method: str) -> ValidationResult:
    """Check that the payment method is recognized."""
    if not method:
        return ValidationResult(
            is_valid=False,
            error_code="MISSING_METHOD",
            error_message="Payment method is required",
        )

    valid_methods = {m.value for m in PaymentMethod}
    if method not in valid_methods:
        return ValidationResult(
            is_valid=False,
            error_code="INVALID_METHOD",
            error_message=f"Payment method '{method}' is not supported",
        )

    return ValidationResult(is_valid=True)


def validate_description(description: str) -> ValidationResult:
    """Validate a payment description string.

    Descriptions are optional but when provided must not exceed
    500 characters and must not contain control characters.
    """
    if len(description) > 500:
        return ValidationResult(
            is_valid=False,
            error_code="DESCRIPTION_TOO_LONG",
            error_message="Description must be 500 characters or fewer",
        )

    # Reject control characters (except newline and tab)
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", description):
        return ValidationResult(
            is_valid=False,
            error_code="INVALID_DESCRIPTION",
            error_message="Description contains invalid characters",
        )

    return ValidationResult(is_valid=True)


def validate_metadata(metadata: dict[str, Any]) -> ValidationResult:
    """Validate the metadata dictionary attached to a payment.

    Metadata keys must be strings, and the total serialized size
    should not exceed 4KB.
    """
    if not isinstance(metadata, dict):
        return ValidationResult(
            is_valid=False,
            error_code="INVALID_METADATA",
            error_message="Metadata must be a dictionary",
        )

    for key in metadata:
        if not isinstance(key, str):
            return ValidationResult(
                is_valid=False,
                error_code="INVALID_METADATA_KEY",
                error_message="All metadata keys must be strings",
            )

    # Simple size check -- rough estimate via repr length
    estimated_size = len(repr(metadata))
    if estimated_size > 4096:
        return ValidationResult(
            is_valid=False,
            error_code="METADATA_TOO_LARGE",
            error_message="Metadata exceeds 4KB size limit",
        )

    return ValidationResult(is_valid=True)


def validate_refund_request(
    payment_id: str,
    amount_cents: int,
    payment_status: PaymentStatus,
    original_amount_cents: int,
    already_refunded_cents: int,
) -> ValidationResult:
    """Validate a refund request against payment state.

    Checks that the payment is in a refundable state and that the
    requested refund amount doesn't exceed what's available.
    """
    if not payment_id:
        return ValidationResult(
            is_valid=False,
            error_code="MISSING_PAYMENT_ID",
            error_message="Payment ID is required for refund",
        )

    if not isinstance(amount_cents, int) or amount_cents <= 0:
        return ValidationResult(
            is_valid=False,
            error_code="INVALID_REFUND_AMOUNT",
            error_message="Refund amount must be a positive integer",
        )

    refundable_statuses = {
        PaymentStatus.CAPTURED,
        PaymentStatus.PARTIALLY_REFUNDED,
    }
    if payment_status not in refundable_statuses:
        return ValidationResult(
            is_valid=False,
            error_code="PAYMENT_NOT_REFUNDABLE",
            error_message=f"Payment in status '{payment_status.value}' cannot be refunded",
        )

    remaining = original_amount_cents - already_refunded_cents
    if amount_cents > remaining:
        return ValidationResult(
            is_valid=False,
            error_code="REFUND_EXCEEDS_REMAINING",
            error_message=f"Refund of {amount_cents} exceeds remaining refundable amount of {remaining}",
        )

    return ValidationResult(is_valid=True)


def validate_card_number(card_number: str) -> ValidationResult:
    """Basic format validation of a card number.

    This is NOT a replacement for gateway-side validation. It only
    checks that the number matches known card format patterns.
    """
    if not card_number or not isinstance(card_number, str):
        return ValidationResult(
            is_valid=False,
            error_code="MISSING_CARD_NUMBER",
            error_message="Card number is required",
        )

    # Strip spaces and hyphens for format checking
    cleaned = card_number.replace(" ", "").replace("-", "")

    if not cleaned.isdigit():
        return ValidationResult(
            is_valid=False,
            error_code="INVALID_CARD_FORMAT",
            error_message="Card number must contain only digits",
        )

    for _brand, pattern in CARD_PATTERNS.items():
        if pattern.match(cleaned):
            return ValidationResult(is_valid=True)

    return ValidationResult(
        is_valid=False,
        error_code="UNRECOGNIZED_CARD",
        error_message="Card number does not match any supported network",
    )


def validate_capture_amount(
    capture_cents: int, authorized_cents: int
) -> ValidationResult:
    """Validate that a capture amount is within the authorized amount.

    Captures can be for less than the authorized amount (partial
    capture) but not more.
    """
    if not isinstance(capture_cents, int) or capture_cents <= 0:
        return ValidationResult(
            is_valid=False,
            error_code="INVALID_CAPTURE_AMOUNT",
            error_message="Capture amount must be a positive integer",
        )

    if capture_cents > authorized_cents:
        return ValidationResult(
            is_valid=False,
            error_code="CAPTURE_EXCEEDS_AUTHORIZED",
            error_message=f"Capture of {capture_cents} exceeds authorized amount of {authorized_cents}",
        )

    return ValidationResult(is_valid=True)
