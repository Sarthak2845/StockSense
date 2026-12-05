"""Verify that approving the seeded suggestion reduces live cancellations."""

import time
import uuid

import send
from live_gate import get
from phase1_gate import compose, psql, run_events
from race_gate import post

SKU = "DEMO-REPLAY"


def wait_for_sales(env, run, wanted):
    deadline = time.monotonic() + 15
    while run_events(env, run, "sale") < wanted:
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Sales did not drain for {run}")
        time.sleep(0.15)


def round_of_orders(sender, env, api, token, product, run):
    post(f"{api}/products/{product}/restock", {"quantity": 2}, token, run)
    path, body = send.build_sale("counter", run, 1, "TIN-8IN", 1)
    body.update(sku=SKU, quantity=2, price=105)
    if sender.send("counter", path, body) != 202:
        raise RuntimeError("Counter order did not reach intake")
    wait_for_sales(env, run, 1)
    # Replay compares later demand after the earlier sale has left the scoring window.
    time.sleep(2.1)
    for n in (2, 3):
        path, body = send.build_sale("amazon", run, n, "TIN-8IN", 1)
        body["Payload"]["OrderItems"][0].update(SellerSKU=SKU, ItemPrice={"Amount": "150.00", "CurrencyCode": "INR"})
        if sender.send("amazon", path, body) != 202:
            raise RuntimeError("Amazon order did not reach intake")
    wait_for_sales(env, run, 3)
    return run_events(env, run, "cancel")


def main():
    env = send.load_env()
    psql(env, open_demo_seed())
    compose("exec", "-T", "suggestions", "python", "-m", "intelligence.suggest", "--once")
    api = f"http://127.0.0.1:{env.get('API_PORT', '8000')}"
    token = post(api + "/auth/login", {
        "username": env.get("DASHBOARD_OWNER_USER", "owner"),
        "password": env.get("DASHBOARD_OWNER_PASSWORD", ""),
    })["access_token"]
    product = next(row for row in get(api + "/products", token) if row["sku"] == SKU)
    suggestion = next(
        (row for row in get(api + "/suggestions", token) if row["sku"] == SKU and row["rule"]["channel"] == "amazon"),
        None,
    )
    if not suggestion or product["on_hand"] != 0 or product["reserved"] != 0:
        raise SystemExit("Use a dedicated Compose stack with a fresh replay demonstration SKU.")
    sender = send.Sender(f"http://127.0.0.1:{env.get('INTAKE_PORT', '8080')}", env)
    run = f"approval-{uuid.uuid4().hex[:12]}"
    before = round_of_orders(sender, env, api, token, product["id"], run + "-before")
    post(f"{api}/suggestions/{suggestion['id']}/approve", {}, token)
    after = round_of_orders(sender, env, api, token, product["id"], run + "-after")
    if (before, after) != (2, 1):
        raise SystemExit(f"Unexpected cancellations: {before} before, {after} after")
    print(f"SUGGESTION GATE PASSED | cancellations before {before} | after {after}")


def open_demo_seed():
    from phase1_gate import REPO

    return (REPO / "db" / "demo_suggestions.sql").read_text(encoding="utf-8")


if __name__ == "__main__":
    main()
