"""Inventory reservation service.

Scenario: inventory and orders now import each other, and ``available`` calls
back into the order service, creating a module cycle and a function cycle.
"""
from __future__ import annotations

from app.db import execute
from app.services import orders


def reserve(sku, quantity):
    """Decrement available stock for a SKU."""
    execute(
        None,
        "UPDATE inventory SET available = available - ? WHERE sku = ?",
        (quantity, sku),
    )
    return True


def available(sku):
    """Return currently available units for a SKU."""
    execute(None, "SELECT available FROM inventory WHERE sku = ?", (sku,))
    order = orders.fetch_order(sku)
    return adjust(order)


def adjust(order):
    """Recursive helper: terminates statically because traversal is bounded."""
    if not order:
        return 0
    return adjust(None) + 1
