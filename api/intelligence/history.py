"""Load the same replay inputs for both suggestions and custom what-if."""

from dataclasses import dataclass
from datetime import datetime

from psycopg import Connection

from intelligence.replay import Event, Result, Rule, replay


@dataclass
class History:
    product_id: int
    opening: int
    orders: dict
    events: list[Event]
    active_rules: list[Rule]

    def run(self, candidate: Rule | None = None) -> Result:
        rules = self.active_rules
        if candidate is not None:
            rules = [rule for rule in rules if (rule.channel, rule.kind) != (candidate.channel, candidate.kind)]
            rules.append(candidate)
        return replay(self.events, rules, {self.product_id: self.opening}, self.orders)


def load_history(conn: Connection, product: int, start: datetime, end: datetime) -> History:
    opening = conn.execute(
        """SELECT COALESCE(SUM(quantity), 0) AS units FROM events
           WHERE product_id = %s AND recorded_at < %s""", (product, start),
    ).fetchone()["units"]
    orders = conn.execute(
        """SELECT channel, order_id, -SUM(quantity) AS units FROM events
           WHERE product_id = %s AND recorded_at < %s AND order_id IS NOT NULL
           GROUP BY channel, order_id HAVING SUM(quantity) < 0""", (product, start),
    ).fetchall()
    opening_orders = {(product, row["channel"], row["order_id"]): row["units"] for row in orders}
    rows = conn.execute(
        """SELECT e.id, e.occurred_at, e.type, e.quantity, e.channel, e.order_id,
                  COALESCE(e.unit_price - p.cost_price, 0) AS unit_margin,
                  e.payload->>'requested_quantity' AS requested
           FROM events e JOIN products p ON p.id = e.product_id
           WHERE e.product_id = %s AND e.recorded_at >= %s AND e.recorded_at < %s
             AND (e.payload->>'source') IS DISTINCT FROM 'conflict_resolution'""",
        (product, start, end),
    ).fetchall()
    events = []
    for row in rows:
        units = row["quantity"]
        if row["requested"] and row["type"] in {"sale", "return", "cancel"}:
            try:
                units = abs(int(row["requested"]))
            except (ValueError, OverflowError):
                pass  # Previously imported rows can lack a usable original quantity.
        events.append(Event(row["id"], row["occurred_at"], product, row["type"], units,
                            row["channel"], row["order_id"], row["unit_margin"]))
    rules = [
        Rule(product, row["channel"], row["units"]) for row in conn.execute(
            """SELECT channel, SUM(units) AS units FROM allocation_rules
               WHERE product_id = %s AND active AND kind = 'reserve' AND channel IS NOT NULL
               GROUP BY channel""", (product,),
        ).fetchall()
    ]
    return History(product, opening, opening_orders, events, rules)
