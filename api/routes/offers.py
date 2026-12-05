from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from psycopg import Connection

from auth import require_owner
from db import get_conn

router = APIRouter(prefix="/offers", tags=["offers"], dependencies=[Depends(require_owner)])


@router.get("")
def list_offers(
    status: Literal["draft", "approved", "discarded"] = "draft",
    conn: Connection = Depends(get_conn),
) -> list[dict]:
    """Soft-cancel drafts for customers whose orders lost a conflict (FR-4.5)."""
    return conn.execute(
        """SELECT o.id, o.conflict_id, o.channel, o.order_id, o.message, o.status, o.restock_eta,
                  o.created_at, o.decided_by, o.decided_at, p.sku, s.sku AS substitute_sku, s.name AS substitute_name
           FROM offers o JOIN products p ON p.id = o.product_id
           LEFT JOIN products s ON s.id = o.substitute_product_id
           WHERE o.status = %s ORDER BY o.id DESC LIMIT 100""", (status,),
    ).fetchall()


def decide(conn, offer_id, status, user):
    with conn.transaction():
        row = conn.execute("SELECT status FROM offers WHERE id = %s FOR UPDATE", (offer_id,)).fetchone()
        if not row:
            raise HTTPException(404, "offer not found")
        if row["status"] == status:
            return {"id": offer_id, "status": status}
        if row["status"] != "draft":
            raise HTTPException(409, "offer already decided")
        conn.execute("UPDATE offers SET status = %s, decided_by = %s, decided_at = now() WHERE id = %s",
                     (status, user["sub"], offer_id))
    return {"id": offer_id, "status": status}


@router.post("/{offer_id}/approve")
def approve(offer_id: int, user: dict = Depends(require_owner), conn: Connection = Depends(get_conn)) -> dict:
    """Mark the draft ready to send. StockSense itself never messages the customer."""
    return decide(conn, offer_id, "approved", user)


@router.post("/{offer_id}/discard")
def discard(offer_id: int, user: dict = Depends(require_owner), conn: Connection = Depends(get_conn)) -> dict:
    return decide(conn, offer_id, "discarded", user)
