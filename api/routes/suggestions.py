from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from psycopg import Connection

from auth import require_owner
from db import get_conn

router = APIRouter(prefix="/suggestions", tags=["suggestions"], dependencies=[Depends(require_owner)])


@router.get("")
def list_suggestions(
    status: Literal["pending", "approved", "rejected"] = "pending",
    conn: Connection = Depends(get_conn),
) -> list[dict]:
    return conn.execute(
        """SELECT s.*, p.sku FROM suggestions s JOIN products p ON p.id = (s.rule->>'product_id')::int
           WHERE s.status = %s ORDER BY s.id DESC LIMIT 100""", (status,),
    ).fetchall()


def decide(conn, suggestion_id, status, user):
    with conn.transaction():
        row = conn.execute(
            "SELECT rule, status FROM suggestions WHERE id = %s FOR UPDATE", (suggestion_id,),
        ).fetchone()
        if not row:
            raise HTTPException(404, "suggestion not found")
        if row["status"] == status:
            return {"id": suggestion_id, "status": status}
        if row["status"] != "pending":
            raise HTTPException(409, "suggestion already decided")
        if status == "approved":
            rule = row["rule"]
            product, channel, units = rule["product_id"], rule["channel"], rule["units"]
            conn.execute("SELECT id FROM products WHERE id = %s FOR NO KEY UPDATE", (product,))
            conn.execute("SELECT product_id FROM stock_snapshot WHERE product_id = %s FOR UPDATE", (product,))
            conn.execute(
                """UPDATE allocation_rules SET active = false
                   WHERE product_id = %s AND channel = %s AND kind = 'reserve' AND active""",
                (product, channel),
            )
            conn.execute(
                """INSERT INTO allocation_rules (product_id, channel, kind, units, approved_by, approved_at)
                   VALUES (%s, %s, 'reserve', %s, %s, now())""", (product, channel, units, user["sub"]),
            )
            conn.execute("UPDATE stock_snapshot SET updated_at = now() WHERE product_id = %s", (product,))
        conn.execute("UPDATE suggestions SET status = %s WHERE id = %s", (status, suggestion_id))
    return {"id": suggestion_id, "status": status}


@router.post("/{suggestion_id}/approve")
def approve(suggestion_id: int, user: dict = Depends(require_owner), conn: Connection = Depends(get_conn)):
    return decide(conn, suggestion_id, "approved", user)


@router.post("/{suggestion_id}/reject")
def reject(suggestion_id: int, user: dict = Depends(require_owner), conn: Connection = Depends(get_conn)):
    return decide(conn, suggestion_id, "rejected", user)
