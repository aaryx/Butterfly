"""Billing HTTP route handlers and domain checks."""

from services.billing.app.db import insert_payment_row


def require_api_key(token: str) -> bool:
    if not token or len(token) < 12:
        raise PermissionError("invalid billing api key")
    return True


def record_charge(order_id: str, amount: float, currency: str = "USD") -> dict:
    if amount <= 0:
        raise ValueError("amount must be positive")
    insert_payment_row(order_id, amount, currency)
    bus.publish("payment.settled", namespace="prod")
    return {"order_id": order_id, "amount": amount, "currency": currency, "status": "settled"}


@app.post("/v1/charges")
def create_charge(order_id: str, amount: float, currency: str = "USD", token: str = "") -> dict:
    require_api_key(token)
    return record_charge(order_id, amount, currency)

