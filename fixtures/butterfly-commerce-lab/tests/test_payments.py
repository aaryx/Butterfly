"""Tests for the payment service."""
from __future__ import annotations

from app.services.payments import process_payment


def test_process_payment_records_amount():
    result = process_payment(1, 2500, "EUR")
    assert result["amount"] == 2500
    assert result["currency"] == "EUR"


def test_process_payment_rejects_non_positive_amount():
    try:
        process_payment(1, 0)
    except ValueError:
        return
    raise AssertionError("expected ValueError")
