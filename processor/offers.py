"""Soft-cancel drafts (FR-4.5): what the seller may send a customer whose order lost a conflict.

Drafts are stored for approval and never sent automatically.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

# Substitutes must be in the same product family (SKU prefix) or cost within this share.
PRICE_TOLERANCE = 0.3

SUBSTITUTE_SQL = """
    SELECT p.id, p.sku, p.name
    FROM products p JOIN stock_snapshot s ON s.product_id = p.id
    WHERE p.id <> %(product)s
      AND s.on_hand - COALESCE((
            SELECT SUM(r.units) FROM allocation_rules r
            WHERE r.active AND r.kind = 'reserve' AND r.product_id = p.id AND r.channel IS DISTINCT FROM %(channel)s
          ), 0) >= %(units)s
      AND (split_part(p.sku, '-', 1) = split_part(%(sku)s, '-', 1)
           OR abs(p.cost_price - %(cost)s) <= %(tolerance)s * %(cost)s)
    ORDER BY split_part(p.sku, '-', 1) = split_part(%(sku)s, '-', 1) DESC,
             abs(p.cost_price - %(cost)s), p.id
    LIMIT 1
"""

# Expected restock = last restock + the average gap between restocks; none if unknown or overdue.
RESTOCK_ETA_SQL = """
    WITH restocks AS (
      SELECT recorded_at, recorded_at - lag(recorded_at) OVER (ORDER BY recorded_at, id) AS gap
      FROM events WHERE product_id = %s AND type = 'restock' AND quantity > 0
    )
    SELECT eta FROM (SELECT (max(recorded_at) + avg(gap))::date AS eta FROM restocks) t
    WHERE eta >= current_date
"""


@dataclass(frozen=True)
class Substitute:
    id: int
    sku: str
    name: str


def draft_message(order_id: str | None, product_name: str, substitute: Substitute | None,
                  restock_eta: date | None) -> str:
    order = f"order {order_id}" if order_id else "your order"
    text = f"Sorry, we could not fulfil {order} for {product_name}: the last unit sold out moments earlier."
    if substitute:
        return text + f" We can send {substitute.name} ({substitute.sku}) instead, or refund you in full."
    if restock_eta:
        return text + f" We expect it back in stock by {restock_eta:%d %b %Y} and can reserve one for you."
    return text + " We can notify you as soon as it is back in stock."


def draft_offer(cur, conflict_id: int, product_id: int, sku: str, cost_price: float, loser) -> None:
    """Store a draft for one cancelled order. Runs inside the conflict's transaction."""
    cur.execute("SELECT name FROM products WHERE id = %s", (product_id,))
    product_name = cur.fetchone()[0]
    cur.execute(SUBSTITUTE_SQL, {
        "product": product_id, "channel": loser.channel, "units": loser.units, "sku": sku,
        "cost": cost_price, "tolerance": PRICE_TOLERANCE,
    })
    row = cur.fetchone()
    substitute = Substitute(*row) if row else None
    eta = None
    if substitute is None:
        cur.execute(RESTOCK_ETA_SQL, (product_id,))
        found = cur.fetchone()
        eta = found[0] if found else None
    cur.execute(
        """INSERT INTO offers (conflict_id, product_id, channel, order_id, substitute_product_id, restock_eta, message)
           VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (conflict_id) DO NOTHING""",
        (conflict_id, product_id, loser.channel, loser.order_id, substitute.id if substitute else None, eta,
         draft_message(loser.order_id, product_name, substitute, eta)),
    )
