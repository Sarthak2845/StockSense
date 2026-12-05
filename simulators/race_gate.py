"""Run the 200 last-unit races against two Compose workers and verify each race."""

import argparse
import json
import time
import urllib.request
import uuid

import send
from phase1_gate import compose, psql, run_events, stock_by_sku


def post(url, body, token=None, key=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if key:
        headers["Idempotency-Key"] = key
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=10) as response:
        return json.load(response)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=200)
    parser.add_argument("--timeout", type=float, default=20)
    args = parser.parse_args()
    if args.rounds < 1 or args.timeout <= 0:
        parser.error("--rounds and --timeout must be positive")
    env = send.load_env()
    sku = "TIN-8IN"
    worker_ids = compose("ps", "--status", "running", "-q", "processor", capture=True).splitlines()
    if len(worker_ids) != 2:
        raise SystemExit(f"Expected exactly two running processor containers; found {len(worker_ids)}.")
    pid = psql(env, "SELECT id FROM products WHERE sku = 'TIN-8IN'")[0][0]
    if psql(env, f"SELECT 1 FROM allocation_rules WHERE product_id = {pid} AND active LIMIT 1"):
        raise SystemExit("Use a dedicated test stack without active rules on TIN-8IN.")
    api = f"http://127.0.0.1:{env.get('API_PORT', '8000')}"
    token = post(api + "/auth/login", {
        "username": env.get("DASHBOARD_OWNER_USER", "owner"),
        "password": env.get("DASHBOARD_OWNER_PASSWORD", ""),
    })["access_token"]
    sender = send.Sender(f"http://127.0.0.1:{env.get('INTAKE_PORT', '8080')}", env)
    prefix = uuid.uuid4().hex[:12]
    checked = 0
    for round_no in range(1, args.rounds + 1):
        run = f"r{prefix}-{round_no}-race"
        on_hand = stock_by_sku(env)[sku]
        if on_hand > 1:
            raise SystemExit(f"{sku} starts with {on_hand} units. Use a dedicated stack seeded with one unit.")
        if on_hand == 0:
            post(f"{api}/products/{pid}/restock", {"quantity": 1, "note": f"Race gate {run}"}, token, run)
        accepted_before = sender.statuses.get(202, 0)
        send.run_race(argparse.Namespace(race=sku, seed=round_no), sender, run)
        if sender.statuses[202] - accepted_before != 4:
            raise SystemExit(f"Round {round_no}: not all four sales were accepted: {dict(sender.statuses)}")
        deadline = time.monotonic() + args.timeout
        while run_events(env, run, "sale") < 4:
            if time.monotonic() >= deadline:
                raise SystemExit(f"Round {round_no}: sales did not drain")
            time.sleep(0.1)
        kept, lost, explained = map(int, psql(env, f"""
            SELECT count(*) FILTER (WHERE c.id IS NULL), count(c.id),
                   count(c.id) FILTER (WHERE length(btrim(c.reason)) > 0)
            FROM events e LEFT JOIN conflicts c ON c.loser_event = e.id
            WHERE e.product_id = {pid} AND e.type = 'sale' AND e.order_id LIKE '%{run}%'
        """)[0])
        on_hand = stock_by_sku(env)[sku]
        if (kept, lost, explained, on_hand) != (1, 3, 3, 0) or run_events(env, run, "cancel") != 3:
            raise SystemExit(f"Round {round_no}: kept={kept}, lost={lost}, explained={explained}, stock={on_hand}")
        checked += explained
    mismatches = psql(env, """SELECT s.product_id FROM stock_snapshot s
        LEFT JOIN (SELECT product_id, SUM(quantity) AS n FROM events GROUP BY product_id) e USING (product_id)
        WHERE s.on_hand < 0 OR s.on_hand <> COALESCE(e.n, 0)""")
    if mismatches:
        raise SystemExit(f"Stock invariant failed: {mismatches}")
    print(f"PHASE 3 RACE GATE PASSED | Races {args.rounds} | Oversells 0 | Conflicts explained {checked}")


if __name__ == "__main__":
    main()
