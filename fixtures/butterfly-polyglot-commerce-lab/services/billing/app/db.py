"""Persistence helpers for the billing service (read-only static fixture)."""

import os


BILLING_TIMEOUT_SECONDS = int(os.environ.get("BILLING_TIMEOUT_SECONDS", "15"))


def insert_payment_row(order_id: str, amount: float, currency: str) -> str:
    return (
        "INSERT INTO payments (order_id, amount, currency, status) "
        f"VALUES ('{order_id}', {amount}, '{currency}', 'settled')"
    )


def fetch_payment_status(order_id: str) -> str:
    return f"SELECT id, amount, status FROM payments WHERE order_id = '{order_id}'"

