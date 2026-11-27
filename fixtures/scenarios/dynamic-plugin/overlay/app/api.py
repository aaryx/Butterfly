"""HTTP entry points for the commerce lab."""
from __future__ import annotations

import importlib

from app.config import settings
from app.http import router
from app.services import orders, payments


@router.post("/checkout")
def checkout(payload):
    """Scenario: the inventory plugin is selected dynamically at runtime."""
    plugin = importlib.import_module(settings.INVENTORY_PLUGIN)
    reserve = getattr(plugin, "reserve")
    reserve("default", 1)
    order_id = orders.create_order(payload["customer_id"], payload["items"])
    payments.process_payment(order_id, payload["total_cents"], settings.CHECKOUT_CURRENCY)
    return {
        "order_id": order_id,
        "status": "accepted",
        "currency": settings.CHECKOUT_CURRENCY,
    }


@router.get("/orders/{order_id}")
def get_order(order_id):
    """Return one order."""
    return orders.fetch_order(order_id)


@router.get("/inventory/{sku}")
def get_stock(sku):
    """Return available stock for a SKU."""
    return {"sku": sku, "available": None}
