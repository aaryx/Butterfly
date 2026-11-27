"""Orders service exposes an identically named path `/v1/charges` to verify service isolation."""


@app.post("/v1/charges")
def reserve_order_charge(order_id: str) -> dict:
    return {"order_id": order_id, "reserved": True}

