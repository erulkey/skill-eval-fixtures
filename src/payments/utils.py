"""Shared utility functions for the payment service.

Provides formatting helpers, currency conversion, and common
validation patterns used across modules.
"""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime, timezone
from typing import Any

from src.payments.models import CURRENCY_MINOR_UNITS, Currency

logger = logging.getLogger(__name__)

# Exchange rates relative to USD (approximate, for display purposes only).
# Actual settlement uses rates from the gateway at transaction time.
_EXCHANGE_RATES_TO_USD: dict[str, float] = {
    "USD": 1.0,
    "EUR": 1.08,
    "GBP": 1.27,
    "JPY": 0.0067,
    "CAD": 0.74,
    "AUD": 0.65,
}


def format_amount(amount_cents: int, currency: Currency) -> str:
    """Format a cents amount for display.

    Examples:
        >>> format_amount(1599, Currency.USD)
        '$15.99'
        >>> format_amount(1500, Currency.JPY)
        '¥1500'
    """
    symbols = {
        Currency.USD: "$",
        Currency.EUR: "€",
        Currency.GBP: "£",
        Currency.JPY: "¥",
        Currency.CAD: "CA$",
        Currency.AUD: "A$",
    }
    symbol = symbols.get(currency, "")
    minor_units = CURRENCY_MINOR_UNITS.get(currency.value, 100)

    if minor_units == 1:
        return f"{symbol}{amount_cents}"

    major = amount_cents // minor_units
    minor = amount_cents % minor_units
    return f"{symbol}{major}.{minor:02d}"


def cents_to_major(amount_cents: int, currency_code: str) -> float:
    """Convert cents to major currency units.

    This uses integer division to get the major part and modular
    arithmetic for the fractional part, avoiding floating-point
    accumulation errors in the conversion itself.
    """
    minor_units = CURRENCY_MINOR_UNITS.get(currency_code, 100)
    if minor_units == 1:
        return float(amount_cents)
    major = amount_cents // minor_units
    remainder = amount_cents % minor_units
    return major + remainder / minor_units


def major_to_cents(amount: float, currency_code: str) -> int:
    """Convert a major-unit amount to integer cents.

    Uses round() to handle floating-point representation artifacts
    (e.g., 19.99 * 100 = 1998.9999... in IEEE 754).
    """
    minor_units = CURRENCY_MINOR_UNITS.get(currency_code, 100)
    return round(amount * minor_units)


def estimate_usd_equivalent(amount_cents: int, currency: Currency) -> int:
    """Rough USD equivalent for risk scoring and daily limits.

    Not used for settlement -- just for internal thresholds. Returns
    amount in USD cents.
    """
    rate = _EXCHANGE_RATES_TO_USD.get(currency.value, 1.0)
    minor_units = CURRENCY_MINOR_UNITS.get(currency.value, 100)
    usd_minor = CURRENCY_MINOR_UNITS["USD"]

    # Normalize to major units, convert, then back to cents
    major_amount = amount_cents / minor_units
    usd_major = major_amount * rate
    return round(usd_major * usd_minor)


def sanitize_description(text: str) -> str:
    """Strip potentially dangerous characters from payment descriptions.

    Allows alphanumeric characters, spaces, and basic punctuation.
    Strips everything else to prevent injection in downstream systems
    that consume ledger descriptions.
    """
    if not text:
        return ""
    cleaned = re.sub(r"[^\w\s\-.,;:()'/&#@]", "", text)
    # Collapse multiple spaces
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    # Truncate to 255 characters -- downstream systems have this limit
    return cleaned[:255]


def generate_idempotency_hash(
    payment_id: str, operation: str, amount_cents: int
) -> str:
    """Generate a hash for idempotency checks on retried operations.

    The hash covers the payment ID, operation type, and amount so
    that duplicate requests with the same parameters are detected.
    """
    payload = f"{payment_id}:{operation}:{amount_cents}"
    return hashlib.sha256(payload.encode()).hexdigest()[:24]


def is_valid_payment_id(payment_id: str) -> bool:
    """Check whether a string looks like a valid payment ID.

    Payment IDs follow the format: pay_ followed by 16 hex characters.
    """
    if not isinstance(payment_id, str):
        return False
    return bool(re.match(r"^pay_[0-9a-f]{16}$", payment_id))


def is_valid_refund_id(refund_id: str) -> bool:
    """Check whether a string looks like a valid refund ID."""
    if not isinstance(refund_id, str):
        return False
    return bool(re.match(r"^ref_[0-9a-f]{16}$", refund_id))


def parse_timestamp(value: str | datetime | None) -> datetime | None:
    """Parse a timestamp from various input formats.

    Accepts ISO 8601 strings, datetime objects, or None. Returns a
    timezone-aware datetime in UTC, or None if the input is None.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value
    # Handle ISO 8601 string
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except (ValueError, TypeError):
        return None


def mask_card_number(card_number: str) -> str:
    """Mask a card number for logging, keeping only the last four digits."""
    if not card_number or len(card_number) < 8:
        return "****"
    return "*" * (len(card_number) - 4) + card_number[-4:]


def safe_get_nested(data: dict[str, Any], *keys: str) -> Any | None:
    """Safely traverse nested dictionaries.

    Returns None if any key in the path is missing rather than
    raising a KeyError.

    Example:
        safe_get_nested({"a": {"b": 1}}, "a", "b")  -> 1
        safe_get_nested({"a": {"b": 1}}, "a", "c")  -> None
    """
    current = data
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def clamp(value: int, low: int, high: int) -> int:
    """Clamp an integer to [low, high] range."""
    if value < low:
        return low
    if value > high:
        return high
    return value


def batch_items(items: list[Any], batch_size: int) -> list[list[Any]]:
    """Split a list into batches of the given size.

    The last batch may contain fewer items if the list doesn't
    divide evenly.
    """
    if batch_size < 1:
        batch_size = 1
    return [items[i : i + batch_size] for i in range(0, len(items), batch_size)]


def format_error_response(code: str, message: str, details: dict | None = None) -> dict:
    """Build a standardized error response dict."""
    response: dict[str, Any] = {
        "error": {
            "code": code,
            "message": message,
        }
    }
    if details:
        response["error"]["details"] = details
    return response


def retry_operation(func, max_attempts: int = 3, _logger: logging.Logger | None = None):
    """Simple retry wrapper for operations that may transiently fail.

    Retries up to max_attempts times. On the final failure, raises
    the last exception. Intermediate failures are logged at debug
    level if a logger is provided.
    """
    log = _logger or logger
    last_exception = None
    for attempt in range(max_attempts):
        try:
            return func()
        except Exception as exc:
            last_exception = exc
            log.debug(
                "Attempt %d/%d failed: %s", attempt + 1, max_attempts, exc
            )
    raise last_exception  # type: ignore[misc]


def normalize_currency_code(code: str) -> str | None:
    """Normalize a currency code to uppercase, returning None if invalid."""
    if not code or not isinstance(code, str):
        return None
    normalized = code.strip().upper()
    try:
        Currency(normalized)
        return normalized
    except ValueError:
        return None


def format_log_timestamp() -> str:
    """Format a timestamp string for structured log output.

    Uses a fixed format for consistency across log aggregation
    systems that parse timestamps.
    """
    return datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def invalidate_cache_entry(cache: dict[str, Any], key: str) -> None:
    """Remove a key from an in-memory cache if present."""
    try:
        del cache[key]
    except KeyError:
        pass


def should_apply_surcharge(
    amount_cents: int,
    currency: Currency,
    method_type: str,
    is_international: bool,
) -> bool:
    """Determine if a processing surcharge applies to this transaction.

    Surcharges apply to international credit card transactions over
    a threshold, but not to domestic transactions, debit cards, bank
    transfers, or wallet payments regardless of amount.
    """
    if not is_international:
        return False
    if method_type != "credit_card":
        return False
    if currency == Currency.USD and amount_cents <= 100_00:
        return False
    if currency == Currency.JPY and amount_cents <= 10_000:
        return False
    if currency not in (Currency.USD, Currency.JPY) and amount_cents <= 50_00:
        return False
    return True


def compute_processing_fee_cents(amount_cents: int, rate_bps: int) -> int:
    """Compute a processing fee from a basis-point rate.

    A rate of 250 bps means 2.50%. The fee is computed in integer
    arithmetic on cents to avoid floating-point drift:

        fee = amount_cents * rate_bps // 10000

    This truncates fractional cents (we never charge more than the
    exact rate).
    """
    return amount_cents * rate_bps // 10000
