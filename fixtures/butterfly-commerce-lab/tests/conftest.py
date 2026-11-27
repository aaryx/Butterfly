"""Shared test fixtures for the commerce lab."""

DATABASE_URL = "sqlite:///test-commerce.db"


def make_payload(customer_id=7, total_cents=2500):
    return {
        "customer_id": customer_id,
        "total_cents": total_cents,
        "items": [{"sku": "widget", "quantity": 2, "price_cents": 1250}],
    }
