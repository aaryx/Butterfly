"""Background worker handling payment events."""
from __future__ import annotations

from app.events import bus
from app.services import inventory


@bus.subscribe("payment.processed")
def handle_payment_processed(order_id, amount):
    """Settle stock once a payment has been processed."""
    inventory.reserve("default", 1)
    return {"order_id": order_id, "amount": amount}
