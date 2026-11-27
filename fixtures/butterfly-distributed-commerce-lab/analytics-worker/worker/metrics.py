def register(bus) -> None:
    bus.subscribe("order.paid", on_order_paid)


def on_order_paid(evt: dict) -> None:
    _record_metric(evt)


def _record_metric(evt: dict) -> None:
    return None

