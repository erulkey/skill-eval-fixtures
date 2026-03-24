# payments-service

Internal payment processing microservice. Handles payment authorization, capture, refunds, and ledger accounting.

## Quick Start

```bash
pytest                    # run test suite
pytest -v                 # verbose output
pytest tests/test_processor.py  # run specific test file
```

## Project Structure

```
src/payments/
  processor.py    -- core payment lifecycle (authorize, capture, void)
  validator.py    -- input validation and business rule checks
  refund.py       -- full and partial refund processing
  models.py       -- dataclass models (Payment, Refund, LedgerEntry)
  ledger.py       -- transaction ledger, balance tracking
  utils.py        -- shared helpers (formatting, currency conversion)
tests/
  test_processor.py   -- payment processing tests
  test_models.py      -- model creation and serialization tests
  test_validator.py   -- validation rule tests
```

## Architecture

Payment flow: request comes in -> validator checks inputs -> processor authorizes -> ledger records transaction -> processor returns result.

Refund flow: refund request -> validator checks eligibility -> refund module processes -> ledger records reversal -> processor updates payment status.

The ledger is the source of truth for all financial state. Payments and refunds are recorded as ledger entries with debit/credit semantics.

## Conventions

- Python 3.11+, type hints on all public functions
- dataclasses for models, no pydantic or attrs
- No external runtime dependencies -- stdlib only
- pytest for tests (only dev dependency)
- Amounts stored as integer cents to avoid floating point issues
- Currency codes follow ISO 4217 (USD, EUR, GBP, etc.)
- Payment IDs prefixed with `pay_`, refund IDs with `ref_`
