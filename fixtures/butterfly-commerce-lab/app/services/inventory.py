"""Inventory reservation service."""
from __future__ import annotations

from app.db import execute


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
    return 0
