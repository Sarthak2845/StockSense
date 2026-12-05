"""Deliver committed channel stock updates independently of the sale worker."""

import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import httpx
import psycopg
from psycopg.rows import dict_row

from db import database_url

log = logging.getLogger(__name__)


def push(client, row, channel, quantity):
    path = f"/{quote(channel, safe='')}/stock/{quote(row['sku'], safe='')}"
    try:
        client.put(path, json={"quantity": quantity, "version": row["version"]}).raise_for_status()
        return True
    except httpx.HTTPError as exc:
        log.warning("Stock push for %s/%s failed: %s", channel, row["sku"], exc)
        return False


def deliver(conn, client, pool):
    rows = conn.execute(
        """SELECT q.product_id, q.version, p.sku,
                  jsonb_object_agg(c.code, GREATEST(0, s.on_hand - COALESCE(r.units, 0))) AS channels
           FROM channel_stock_pushes q JOIN products p ON p.id = q.product_id
           JOIN stock_snapshot s ON s.product_id = q.product_id CROSS JOIN channels c
           LEFT JOIN LATERAL (
             SELECT SUM(units) AS units FROM allocation_rules
             WHERE active AND kind = 'reserve' AND product_id = p.id AND channel <> c.code
           ) r ON true
           GROUP BY q.product_id, q.version, p.sku ORDER BY q.version"""
    ).fetchall()
    jobs = [
        (row, [pool.submit(push, client, row, channel, quantity)
               for channel, quantity in row["channels"].items()])
        for row in rows
    ]
    for row, futures in jobs:
        results = [future.result() for future in futures]
        if all(results):
            conn.execute(
                "DELETE FROM channel_stock_pushes WHERE product_id = %s AND version = %s",
                (row["product_id"], row["version"]),
            )


def main():
    logging.basicConfig(level=logging.INFO)
    base_url = os.environ["CHANNEL_SIM_URL"].rstrip("/")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    with httpx.Client(base_url=base_url, timeout=0.75, trust_env=False) as client, ThreadPoolExecutor(max_workers=16) as pool:
        while True:
            try:
                with psycopg.connect(database_url(), autocommit=True, row_factory=dict_row, connect_timeout=5) as conn:
                    while True:
                        deliver(conn, client, pool)
                        time.sleep(0.25)
            except psycopg.Error:
                log.exception("Stock notifier database connection failed")
                time.sleep(2)


if __name__ == "__main__":
    main()
