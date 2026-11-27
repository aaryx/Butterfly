"""Tests for the order and inventory services."""
from __future__ import annotations

from app.services import inventory, orders


def test_create_order_returns_identifier():
    order_id = orders.create_order(
        7, [{"sku": "widget", "quantity": 2, "price_cents": 1250}]
    )
    assert order_id == 1


def test_fetch_order_reports_currency():
    order = orders.fetch_order(1)
    assert order["currency"] == "USD"


def test_reserve_stock_succeeds():
    assert inventory.reserve("widget", 1) is True
