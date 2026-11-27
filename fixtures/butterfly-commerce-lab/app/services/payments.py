"""Payment processing service."""
from __future__ import annotations

from app.config import settings
from app.db import execute
from app.events import bus

PAYMENT_TIMEOUT_SECONDS = 30


def process_payment(order_id, amount, currency="USD", *, idempotency_key=None):
    """Charge an order and record the payment.

    ``currency`` is part of the public signature: callers pass it explicitly.
    """
    if amount <= 0:
        raise ValueError("amount must be positive")
    api_key = settings.PAYMENT_API_KEY
    execute(
        None,
        "INSERT INTO payments (order_id, amount, currency) VALUES (?, ?, ?)",
        (order_id, amount, currency),
    )
    bus.publish("payment.processed", order_id=order_id, amount=amount)
    return {
        "order_id": order_id,
        "amount": amount,
        "currency": currency,
        "timeout": PAYMENT_TIMEOUT_SECONDS,
        "api_key_configured": bool(api_key),
        "idempotency_key": idempotency_key,
    }
