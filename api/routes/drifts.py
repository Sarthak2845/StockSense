import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg import Connection

import reconcile
from auth import require_owner, require_user
from db import get_conn

router = APIRouter(prefix="/drifts", tags=["reconciliation"])


@router.get("", dependencies=[Depends(require_user)])
def list_drifts(
    status: str = Query("open", pattern="^(open|resolved|all)$"),
    limit: int = Query(100, ge=1, le=500),
    conn: Connection = Depends(get_conn),
) -> list[dict]:
    """Differences between a channel's stock and ours (FR-5.2), newest first."""
    return conn.execute(
        """SELECT d.id, d.product_id, p.sku, p.name, d.channel, d.ours, d.theirs, d.resolved, d.detected_at
           FROM drifts d JOIN products p ON p.id = d.product_id
           WHERE %(status)s = 'all' OR d.resolved = (%(status)s = 'resolved')
           ORDER BY d.detected_at DESC, d.id DESC LIMIT %(limit)s""",
        {"status": status, "limit": limit},
    ).fetchall()


@router.post("/check", dependencies=[Depends(require_owner)])
def check_now(conn: Connection = Depends(get_conn)) -> dict:
    """Run reconciliation now instead of waiting for the nightly job (FR-5.1)."""
    with reconcile.client() as http:
        return reconcile.reconcile(conn, http)


@router.post("/{drift_id}/fix", dependencies=[Depends(require_owner)])
def fix(drift_id: int, conn: Connection = Depends(get_conn)) -> dict:
    """Push our current value to the channel and close the drift (one click, FR-5.2)."""
    with conn.transaction():
        drift = conn.execute(
            "SELECT product_id, channel, resolved FROM drifts WHERE id = %s FOR UPDATE", (drift_id,),
        ).fetchone()
        if not drift:
            raise HTTPException(404, "drift not found")
        if drift["resolved"]:
            return {"id": drift_id, "resolved": True}
        current = next(row for row in reconcile.expected(conn, drift["product_id"])
                       if row["channel"] == drift["channel"])
        try:
            with reconcile.client() as http:
                reconcile.push(http, drift["channel"], current["sku"], current["ours"])
        except httpx.HTTPError as exc:
            raise HTTPException(502, f"{drift['channel']} did not accept the stock update") from exc
        conn.execute("UPDATE drifts SET ours = %s, theirs = %s, resolved = true WHERE id = %s",
                     (current["ours"], current["ours"], drift_id))
    return {"id": drift_id, "resolved": True, "channel": drift["channel"], "pushed": current["ours"]}
