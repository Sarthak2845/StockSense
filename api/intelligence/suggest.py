"""Generate daily suggestions from the last 30 days of conflict history."""

import logging
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from db import database_url
from intelligence.history import load_history
from intelligence.replay import Rule

log = logging.getLogger(__name__)


def generate(conn, until: datetime) -> int:
    cutoff = until - timedelta(days=30)
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(56907002)")
        conflicts = conn.execute(
            """SELECT c.id, c.product_id, e.channel, -e.quantity AS units,
                      (c.created_at AT TIME ZONE 'UTC')::date AS day
               FROM conflicts c JOIN events e ON e.id = c.loser_event
               WHERE c.created_at >= %s AND c.created_at < %s AND e.channel IS NOT NULL
               ORDER BY c.id""", (cutoff, until),
        ).fetchall()
        groups = defaultdict(list)
        for row in conflicts:
            groups[row["product_id"], row["channel"]].append(row)
        candidates = {key: rows for key, rows in groups.items() if len(rows) >= 5}
        return sum(_suggest_product(conn, product, candidates, cutoff, until)
                   for product in sorted({key[0] for key in candidates}))


def _suggest_product(conn, product, candidates, cutoff, until):
    history = load_history(conn, product, cutoff, until)
    before = history.run()
    count = 0
    for (pid, channel), conflicts in candidates.items():
        if pid != product:
            continue
        daily = Counter()
        for conflict in conflicts:
            daily[conflict["day"]] += conflict["units"]
        units = max(daily.values())
        if any(rule.channel == channel and rule.units >= units for rule in history.active_rules):
            continue
        after = history.run(Rule(product, channel, units))
        savings = before.lost_margin - after.lost_margin
        if savings <= Decimal(0):
            continue
        rule = {"product_id": product, "channel": channel, "kind": "reserve", "units": units}
        evidence = {"conflict_ids": [row["id"] for row in conflicts], "count": len(conflicts)}
        existing = conn.execute(
            """SELECT 1 FROM suggestions WHERE rule->>'product_id' = %s AND rule->>'channel' = %s
               AND (status = 'pending' OR (rule = %s AND evidence = %s))""",
            (str(product), channel, Jsonb(rule), Jsonb(evidence)),
        ).fetchone()
        if existing:
            continue
        conn.execute(
            "INSERT INTO suggestions (rule, evidence, whatif_result) VALUES (%s, %s, %s)",
            (Jsonb(rule), Jsonb(evidence), Jsonb({
                "before_cancellations": before.cancellations, "after_cancellations": after.cancellations,
                "before_lost_margin": str(before.lost_margin), "after_lost_margin": str(after.lost_margin),
                "rs_saved": str(savings),
            })),
        )
        count += 1
    return count


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    while True:
        try:
            with psycopg.connect(database_url(), autocommit=True, row_factory=dict_row, connect_timeout=5) as conn:
                log.info("Created %d suggestions", generate(conn, datetime.now(timezone.utc)))
        except psycopg.Error:
            if args.once:
                raise
            log.exception("Suggestion job failed")
            time.sleep(30)
            continue
        if args.once:
            return
        time.sleep(86400)


if __name__ == "__main__":
    main()
