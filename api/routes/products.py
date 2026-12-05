from datetime import datetime
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from auth import require_owner
from db import get_conn

router = APIRouter(prefix="/products", tags=["products"])

# Alert when stock would run out within this many days at the 7-day sales rate (FR-6.6).
LOW_COVER_DAYS = 3


def _alert(product: dict) -> str | None:
    if product["on_hand"] <= (product["low_stock_at"] or 0):
        return f"At or below the low-stock level of {product['low_stock_at']}"
    cover = product["days_cover"]
    if cover is not None and cover < LOW_COVER_DAYS:
        return f"About {cover:.1f} days left at {product['daily_sales']:.1f} sold per day"
    return None


@router.get("")
def list_products(conn: Connection = Depends(get_conn)) -> list[dict]:
    """Products with current stock (FR-6.1) and low-stock alerts from 7-day sales speed (FR-6.6)."""
    rows = conn.execute(
        """SELECT p.id, p.sku, p.name, p.cost_price, p.low_stock_at,
                  round(v.sold / 7.0, 2)::float AS daily_sales,
                  CASE WHEN v.sold > 0 THEN round(COALESCE(s.on_hand, 0) / (v.sold / 7.0), 1)::float END AS days_cover,
                  COALESCE(s.on_hand, 0) AS on_hand,
                  COALESCE(s.reserved, 0) + COALESCE(r.total, 0) AS reserved,
                  GREATEST(0, COALESCE(s.on_hand, 0) - COALESCE(s.reserved, 0)
                    - COALESCE(r.total, 0)) AS available,
                  channel_stock.quantities AS channels,
                  COALESCE(s.on_hand, 0) <= p.low_stock_at AS low_stock,
                  s.updated_at
           FROM products p LEFT JOIN stock_snapshot s ON s.product_id = p.id
           LEFT JOIN LATERAL (
             SELECT SUM(units) AS total FROM allocation_rules
             WHERE active AND kind = 'reserve' AND product_id = p.id
           ) r ON true
           LEFT JOIN LATERAL (
             SELECT jsonb_object_agg(c.code,
               GREATEST(0, COALESCE(s.on_hand, 0) - COALESCE(r.total, 0) + COALESCE(own.units, 0))) AS quantities
             FROM channels c
             LEFT JOIN LATERAL (
               SELECT SUM(units) AS units FROM allocation_rules
               WHERE active AND kind = 'reserve' AND product_id = p.id AND channel = c.code
             ) own ON true
           ) channel_stock ON true
           LEFT JOIN LATERAL (
             SELECT GREATEST(0, COALESCE(-SUM(quantity) FILTER (WHERE type = 'sale'), 0)
                              - COALESCE(SUM(quantity) FILTER (WHERE type = 'cancel'), 0)) AS sold
             FROM events WHERE product_id = p.id AND recorded_at >= now() - interval '7 days'
           ) v ON true
           ORDER BY p.sku"""
    ).fetchall()
    for row in rows:
        row["alert"] = _alert(row)
    return rows


def _require_product(conn: Connection, product_id: int) -> dict:
    row = conn.execute("SELECT id, sku, name FROM products WHERE id = %s", (product_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="product not found")
    return row


class Restock(BaseModel):
    quantity: int = Field(gt=0, le=2_147_483_647, strict=True)
    note: str | None = Field(default=None, max_length=1000)


@router.post("/{product_id}/restock", status_code=201)
def restock(
    product_id: int,
    body: Restock,
    user: dict = Depends(require_owner),
    conn: Connection = Depends(get_conn),
    key: str | None = Header(default=None, alias="Idempotency-Key", min_length=1, max_length=120),
) -> dict:
    external_id = f"restock-{product_id}-{key or uuid4().hex}"
    with conn.transaction():
        _require_product(conn, product_id)
        conn.execute(
            "INSERT INTO stock_snapshot (product_id, on_hand) VALUES (%s, 0) ON CONFLICT DO NOTHING",
            (product_id,),
        )
        stock = conn.execute(
            "SELECT on_hand FROM stock_snapshot WHERE product_id = %s FOR UPDATE", (product_id,)
        ).fetchone()["on_hand"]
        previous = conn.execute(
            "SELECT id, quantity, payload FROM events WHERE channel IS NULL AND external_event_id = %s",
            (external_id,),
        ).fetchone()
        if previous:
            if previous["quantity"] != body.quantity or previous["payload"].get("note") != body.note:
                raise HTTPException(409, "idempotency key already used with a different restock")
            return {"event_id": previous["id"], "on_hand": stock}
        if stock + body.quantity > 2_147_483_647:
            raise HTTPException(409, "restock exceeds the stock limit")
        event_id = conn.execute(
            """INSERT INTO events (external_event_id, product_id, type, quantity, occurred_at, payload)
               VALUES (%s, %s, 'restock', %s, now(), %s) RETURNING id""",
            (external_id, product_id, body.quantity, Jsonb({"note": body.note, "actor": user["sub"]})),
        ).fetchone()["id"]
        stock += body.quantity
        conn.execute(
            """UPDATE stock_snapshot SET on_hand = %s, last_event_id = %s, updated_at = now()
               WHERE product_id = %s""",
            (stock, event_id, product_id),
        )
    return {"event_id": event_id, "on_hand": stock}


@router.get("/{product_id}/events")
def product_events(
    product_id: int,
    from_: datetime | None = Query(None, alias="from"),
    to: datetime | None = None,
    limit: int = Query(200, ge=1, le=1000),
    conn: Connection = Depends(get_conn),
) -> dict:
    """Event timeline for one product, newest first (FR-6.3)."""
    product = _require_product(conn, product_id)
    events = conn.execute(
        """SELECT e.id, e.external_event_id, e.channel, e.type, e.quantity, e.unit_price,
                  e.order_id, cu.external_id AS customer_ref, e.caused_by,
                  e.occurred_at, e.recorded_at, e.payload->>'note' AS note
           FROM events e LEFT JOIN customers cu ON cu.id = e.customer_id
           WHERE e.product_id = %s
             AND (%s::timestamptz IS NULL OR e.recorded_at >= %s::timestamptz)
             AND (%s::timestamptz IS NULL OR e.recorded_at <= %s::timestamptz)
           ORDER BY e.recorded_at DESC, e.id DESC
           LIMIT %s""",
        (product_id, from_, from_, to, to, limit),
    ).fetchall()
    span = conn.execute(
        "SELECT min(recorded_at) AS first, max(recorded_at) AS last FROM events WHERE product_id = %s", (product_id,),
    ).fetchone()
    return {"product": product, "events": events, "first_recorded_at": span["first"], "last_recorded_at": span["last"]}


@router.get("/{product_id}/stock")
def stock_at(
    product_id: int,
    at: datetime | None = None,
    conn: Connection = Depends(get_conn),
) -> dict:
    """Time travel (PRD 9.4): stock at any past moment = SUM(quantity) of events up to then."""
    product = _require_product(conn, product_id)
    row = conn.execute(
        """SELECT COALESCE(SUM(quantity), 0) AS stock, count(*) AS events_counted
           FROM events
           WHERE product_id = %s AND (%s::timestamptz IS NULL OR recorded_at <= %s::timestamptz)""",
        (product_id, at, at),
    ).fetchone()
    return {"product": product, "at": at, **row}
