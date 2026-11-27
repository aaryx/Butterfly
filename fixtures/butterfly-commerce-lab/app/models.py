"""Domain models for the commerce lab."""
from __future__ import annotations

from dataclasses import dataclass, field

DEFAULT_CURRENCY = "USD"


@dataclass
class OrderLine:
    sku: str
    quantity: int
    price_cents: int


@dataclass
class Order:
    customer_id: int
    currency: str = DEFAULT_CURRENCY
    lines: list[OrderLine] = field(default_factory=list)

    @property
    def total_cents(self) -> int:
        return sum(line.price_cents * line.quantity for line in self.lines)

    def add_line(self, line: OrderLine) -> "Order":
        self.lines.append(line)
        return self
