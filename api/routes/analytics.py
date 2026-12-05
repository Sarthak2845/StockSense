from typing import Literal

from fastapi import APIRouter, Depends, Query
from psycopg import Connection

from auth import require_owner
from db import get_conn

router = APIRouter(prefix="/analytics", tags=["analytics"], dependencies=[Depends(require_owner)])

# Sales that kept their stock: an order line with a later cancel for the same product is excluded.
KEPT_SALES = """
    WITH kept AS (
      SELECT e.channel, e.order_id, e.customer_id, e.recorded_at, p.sku, -e.quantity AS units,
             -e.quantity * COALESCE(e.unit_price, 0) AS revenue,
             -e.quantity * (COALESCE(e.unit_price, 0) - p.cost_price) AS margin
      FROM events e JOIN products p ON p.id = e.product_id
      WHERE e.type = 'sale' AND e.quantity < 0
        AND e.recorded_at >= now() - make_interval(days => %(days)s)
        AND NOT EXISTS (
          SELECT 1 FROM events x
          WHERE x.type = 'cancel' AND x.product_id = e.product_id
            AND x.channel IS NOT DISTINCT FROM e.channel AND x.order_id = e.order_id
        )
    )
"""


@router.get("/profit")
def profit(
    group: Literal["channel", "order"] = "channel",
    days: int = Query(30, ge=1, le=365),
    conn: Connection = Depends(get_conn),
) -> dict:
    """Margin of kept sales per channel or per order (FR-6.5). Cancelled orders are excluded."""
    if group == "channel":
        rows = conn.execute(KEPT_SALES + """
            SELECT c.code AS channel, c.name, count(DISTINCT k.order_id) AS orders,
                   COALESCE(sum(k.units), 0) AS units, COALESCE(sum(k.revenue), 0)::float8 AS revenue,
                   COALESCE(sum(k.margin), 0)::float8 AS margin
            FROM channels c LEFT JOIN kept k ON k.channel = c.code
            GROUP BY c.code, c.name ORDER BY margin DESC, c.code""", {"days": days}).fetchall()
    else:
        rows = conn.execute(KEPT_SALES + """
            SELECT channel, order_id, array_agg(DISTINCT sku ORDER BY sku) AS skus, sum(units) AS units,
                   sum(revenue)::float8 AS revenue, sum(margin)::float8 AS margin, max(recorded_at) AS recorded_at
            FROM kept WHERE order_id IS NOT NULL
            GROUP BY channel, order_id ORDER BY max(recorded_at) DESC LIMIT 100""", {"days": days}).fetchall()
    totals = conn.execute(KEPT_SALES + """
        SELECT count(DISTINCT (channel, order_id)) AS orders, COALESCE(sum(units), 0) AS units,
               COALESCE(sum(revenue), 0)::float8 AS revenue, COALESCE(sum(margin), 0)::float8 AS margin FROM kept""",
        {"days": days}).fetchone()
    return {"group": group, "days": days, "rows": rows, "totals": totals}


@router.get("/customers")
def top_customers(
    limit: int = Query(10, ge=1, le=100),
    days: int = Query(30, ge=1, le=365),
    conn: Connection = Depends(get_conn),
) -> list[dict]:
    """Top customers by lifetime value, with their kept orders in the window (FR-6.5)."""
    return conn.execute(KEPT_SALES + """
        SELECT cu.external_id AS customer, cu.channel, cu.lifetime_value::float8 AS lifetime_value,
               count(DISTINCT k.order_id) AS orders, COALESCE(sum(k.margin), 0)::float8 AS margin
        FROM customers cu LEFT JOIN kept k ON k.customer_id = cu.id
        GROUP BY cu.id ORDER BY cu.lifetime_value DESC, 5 DESC, cu.id LIMIT %(limit)s""",
        {"days": days, "limit": limit}).fetchall()
