"""Order service: persistence plus orchestration."""
from __future__ import annotations

from app.config import settings
from app.db import execute
from app.events import bus
from app.services import inventory, payments


def create_order(customer_id, items):
    """Persist an order, reserve inventory and take payment."""
    total = sum(item["price_cents"] for item in items)
    execute(
        None,
        "INSERT INTO orders (customer_id, currency, total_cents, status) VALUES (?, ?, ?, ?)",
        (customer_id, settings.CHECKOUT_CURRENCY_CODE, total, "pending"),
    )
    order_id = 1
    for item in items:
        inventory.reserve(item["sku"], item["quantity"])
    bus.publish("order.created", order_id=order_id, total_cents=total)
    payments.process_payment(order_id, total, settings.CHECKOUT_CURRENCY_CODE)
    return order_id


def fetch_order(order_id):
    """Read one order row.

    Scenario: this reference was missed by the rename and still points at the
    removed key.
    """
    execute(None, "SELECT id, currency, status FROM orders WHERE id = ?", (order_id,))
    return {
        "order_id": order_id,
        "status": "pending",
        "currency": settings.CHECKOUT_CURRENCY,
    }
