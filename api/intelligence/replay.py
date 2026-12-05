"""Compare inventory policies against the same order attempts."""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Iterable, Mapping


@dataclass(frozen=True)
class Event:
    id: int
    occurred_at: datetime
    product_id: int
    type: str
    quantity: int
    channel: str | None = None
    order_id: str | None = None
    unit_margin: Decimal = Decimal(0)


@dataclass(frozen=True)
class Rule:
    product_id: int
    channel: str
    units: int
    kind: str = "reserve"


@dataclass(frozen=True)
class Result:
    cancellations: int
    lost_margin: Decimal


def replay(
    events: Iterable[Event],
    rules: Iterable[Rule],
    opening_stock: Mapping[int, int] | None = None,
    opening_orders: Mapping[tuple[int, str, str], int] | None = None,
) -> Result:
    stock = Counter(opening_stock or {})
    outstanding = Counter(opening_orders or {})
    reservations = Counter()
    totals = Counter()
    caps = {}
    accepted_by_day = Counter()
    for rule in rules:
        if rule.kind == "cap":
            caps[rule.product_id, rule.channel] = rule.units
            continue
        reservations[rule.product_id, rule.channel] += rule.units
        totals[rule.product_id] += rule.units

    cancelled_orders = set()
    cancellations, lost_margin = 0, Decimal(0)
    for event in sorted(events, key=lambda item: (item.occurred_at, item.id)):
        product, channel, quantity = event.product_id, event.channel, event.quantity
        order = (product, channel, event.order_id) if event.order_id else None
        if event.type == "sale":
            units = abs(quantity)
            if not units or order in cancelled_orders:
                continue
            held = totals[product] - reservations[product, channel]
            day = event.occurred_at.astimezone(timezone.utc).date()
            daily_key = (product, channel, day)
            cap = caps.get((product, channel))
            over_cap = cap is not None and accepted_by_day[daily_key] + units > cap
            if over_cap or units > max(stock[product] - held, 0):
                cancellations += 1
                lost_margin += units * event.unit_margin
                continue
            stock[product] -= units
            if cap is not None:
                accepted_by_day[daily_key] += units
            if order:
                outstanding[order] += units
        elif event.type in {"cancel", "return"}:
            if order:
                restored = min(max(quantity, 0), outstanding[order])
                outstanding[order] -= restored
                stock[product] += restored
                if event.type == "cancel":
                    cancelled_orders.add(order)
            else:
                stock[product] += max(quantity, 0)
        elif event.type in {"restock", "adjust"}:
            stock[product] = max(stock[product] + quantity, 0)
    return Result(cancellations, lost_margin)
