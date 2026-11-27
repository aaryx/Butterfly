import commerce_sdk
from fastapi import FastAPI

app = FastAPI()


@app.post("/orders")
def create_order(user: str, amount: int) -> dict:
    return {"user": user, "amount": amount, "ok": True}


def emit_paid(bus, order_id: str) -> None:
    bus.publish("order.paid", {"id": order_id})

