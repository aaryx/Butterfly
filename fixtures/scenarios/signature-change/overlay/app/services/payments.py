"""Payment processing service."""
from __future__ import annotations

from app.config import settings
from app.db import execute
from app.events import bus

PAYMENT_TIMEOUT_SECONDS = 30


def process_payment(order_id, amount, *, idempotency_key=None):
    """Charge an order.

    Scenario: the ``currency`` parameter was removed from the public signature.
    Existing callers still pass it positionally, so their calls are now wrong.
    """
    if amount <= 0:
        raise ValueError("amount must be positive")
    api_key = settings.PAYMENT_API_KEY
    execute(
        None,
        "INSERT INTO payments (order_id, amount, currency) VALUES (?, ?, ?)",
        (order_id, amount, "USD"),
    )
    bus.publish("payment.processed", order_id=order_id, amount=amount)
    return {
        "order_id": order_id,
        "amount": amount,
        "currency": "USD",
        "timeout": PAYMENT_TIMEOUT_SECONDS,
        "api_key_configured": bool(api_key),
        "idempotency_key": idempotency_key,
    }
