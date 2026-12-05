"""Reconciliation (FR-5.1, FR-5.2): compare each channel's stock with StockSense.

Runs nightly as its own service and on demand from POST /drifts/check. Every
difference becomes one open `drifts` row per product and channel; a match closes it.
"""

from __future__ import annotations

import logging
import os
import time
from urllib.parse import quote

import httpx
import psycopg
from psycopg.rows import dict_row

from db import database_url

log = logging.getLogger(__name__)

# What StockSense says each channel may sell: on hand minus units reserved for other
# channels (the same figure the notifier pushes).
EXPECTED_SQL = """
    SELECT p.id AS product_id, p.sku, c.code AS channel,
           GREATEST(0, COALESCE(s.on_hand, 0) - COALESCE(r.units, 0)) AS ours,
           EXISTS (SELECT 1 FROM channel_stock_pushes q WHERE q.product_id = p.id) AS push_pending
    FROM products p CROSS JOIN channels c
    LEFT JOIN stock_snapshot s ON s.product_id = p.id
    LEFT JOIN LATERAL (
      SELECT SUM(units) AS units FROM allocation_rules
      WHERE active AND kind = 'reserve' AND product_id = p.id AND channel <> c.code
    ) r ON true
    WHERE %(product)s::int IS NULL OR p.id = %(product)s::int
    ORDER BY p.id, c.code
"""


def channel_url() -> str:
    return os.environ.get("CHANNEL_SIM_URL", "http://channels:8010").rstrip("/")


def expected(conn, product_id: int | None = None) -> list[dict]:
    return conn.execute(EXPECTED_SQL, {"product": product_id}).fetchall()


def reconcile(conn, client: httpx.Client) -> dict:
    """Read every channel's stock, record differences and close drifts that match again."""
    rows = expected(conn)
    reported: dict[str, dict[str, int]] = {}
    unreachable = []
    for channel in sorted({row["channel"] for row in rows}):
        try:
            response = client.get(f"/{quote(channel, safe='')}/stock")
            response.raise_for_status()
            reported[channel] = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("Could not read %s stock: %s", channel, exc)
            unreachable.append(channel)

    checked = opened = closed = 0
    for row in rows:
        theirs = reported.get(row["channel"], {}).get(row["sku"])
        # Skip what the channel has never been told about, and values a push is still updating.
        if theirs is None or row["push_pending"]:
            continue
        checked += 1
        if theirs == row["ours"]:
            closed += conn.execute(
                "UPDATE drifts SET resolved = true WHERE product_id = %s AND channel = %s AND NOT resolved",
                (row["product_id"], row["channel"]),
            ).rowcount
            continue
        changed = conn.execute(
            """INSERT INTO drifts (product_id, channel, ours, theirs) VALUES (%s, %s, %s, %s)
               ON CONFLICT (product_id, channel) WHERE NOT resolved DO UPDATE
                 SET ours = EXCLUDED.ours, theirs = EXCLUDED.theirs, detected_at = now()
                 WHERE drifts.ours IS DISTINCT FROM EXCLUDED.ours OR drifts.theirs IS DISTINCT FROM EXCLUDED.theirs
               RETURNING (xmax = 0) AS inserted""",
            (row["product_id"], row["channel"], row["ours"], theirs),
        ).fetchone()
        opened += bool(changed and changed["inserted"])
    open_drifts = conn.execute("SELECT count(*) AS n FROM drifts WHERE NOT resolved").fetchone()["n"]
    return {"checked": checked, "new_drifts": opened, "closed": closed, "open_drifts": open_drifts,
            "unreachable_channels": unreachable}


def push(client: httpx.Client, channel: str, sku: str, quantity: int) -> None:
    client.put(f"/{quote(channel, safe='')}/stock/{quote(sku, safe='')}", json={"quantity": quantity}).raise_for_status()


def client() -> httpx.Client:
    return httpx.Client(base_url=channel_url(), timeout=5, trust_env=False)


def main():
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    interval = float(os.getenv("RECONCILE_INTERVAL_SEC", "86400"))
    while True:
        try:
            with psycopg.connect(database_url(), autocommit=True, row_factory=dict_row, connect_timeout=5) as conn, \
                    client() as http:
                log.info("Reconciliation: %s", reconcile(conn, http))
        except psycopg.Error:
            log.exception("Reconciliation failed")
        time.sleep(interval)


if __name__ == "__main__":
    main()
