"""API tests.

The first group needs no database. The second runs against a fresh database built
from db/migrations + db/seed.sql when TEST_DATABASE_URL is set (see processor tests).
"""

import os
import uuid
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import conninfo

import auth
import db
from main import app

ADMIN_URL = os.environ.get("TEST_DATABASE_URL")
DB_DIR = Path(__file__).resolve().parents[2] / "db"


# --- no database -------------------------------------------------------------

def test_health():
    assert TestClient(app).get("/health").json() == {"status": "ok"}


@pytest.fixture
def stub_auth():
    app.dependency_overrides[auth.require_user] = lambda: {"role": "owner", "sub": "test"}
    yield
    app.dependency_overrides.clear()


def test_without_token_returns_401():
    assert TestClient(app).get("/products").status_code == 401


def test_without_database_returns_503(stub_auth):
    assert TestClient(app).get("/products").status_code == 503


def test_bad_time_travel_timestamp_is_422(stub_auth):
    app.dependency_overrides[db.get_conn] = lambda: None
    assert TestClient(app).get("/products/1/stock?at=not-a-date").status_code == 422


# --- with database -----------------------------------------------------------

needs_db = pytest.mark.skipif(not ADMIN_URL, reason="TEST_DATABASE_URL not set")


@pytest.fixture(scope="module")
def client():
    name = f"stocksense_apitest_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    url = conninfo.make_conninfo(ADMIN_URL, dbname=name)
    try:
        with psycopg.connect(url, autocommit=True) as conn:
            for f in sorted((DB_DIR / "migrations").glob("*.sql")):
                conn.execute(f.read_text(encoding="utf-8"))
            conn.execute((DB_DIR / "seed.sql").read_text(encoding="utf-8"))
            pid = conn.execute("SELECT id FROM products WHERE sku = 'TIN-6IN'").fetchone()[0]
            # One sale an hour after opening stock, so time travel has two points.
            conn.execute(
                """INSERT INTO events (external_event_id, channel, product_id, type, quantity, unit_price,
                                       order_id, occurred_at, recorded_at)
                   VALUES ('amz-1', 'amazon', %s, 'sale', -2, 299, 'AMZ-1', now(), now() + interval '1 hour')""",
                (pid,),
            )
            conn.execute("UPDATE stock_snapshot SET on_hand = on_hand - 2 WHERE product_id = %s", (pid,))
        db.open_pool(url)
        with pytest.MonkeyPatch.context() as env:
            env.setenv("JWT_SECRET", "test-dashboard-signing-key")
            env.setenv("DASHBOARD_OWNER_PASSWORD", "test-owner-password")
            env.setenv("DASHBOARD_STAFF_PASSWORD", "test-staff-password")
            auth.seed_users(db._pool)
            c = TestClient(app)
            token = c.post("/auth/login", json={"username": "owner", "password": "test-owner-password"}).json()
            c.headers["Authorization"] = "Bearer " + token["access_token"]
            yield c, pid
    finally:
        db.close_pool()
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@needs_db
def test_products_list_has_stock(client):
    c, _ = client
    rows = c.get("/products").json()
    assert len(rows) == 10
    tin = next(r for r in rows if r["sku"] == "TIN-6IN")
    assert (tin["on_hand"], tin["available"]) == (10, 10)
    assert next(r for r in rows if r["sku"] == "TIN-8IN")["low_stock"] is True


@needs_db
def test_event_timeline_newest_first(client):
    c, pid = client
    body = c.get(f"/products/{pid}/events").json()
    assert [e["type"] for e in body["events"]] == ["sale", "restock"]
    assert c.get("/products/99999/events").status_code == 404


@needs_db
def test_time_travel(client):
    c, pid = client
    now = c.get(f"/products/{pid}/stock").json()
    assert now["stock"] == 10
    from datetime import datetime, timedelta, timezone

    before_sale = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()
    past = c.get(f"/products/{pid}/stock", params={"at": before_sale}).json()
    assert past["stock"] == 12


@needs_db
def test_conflicts_empty_list(client):
    c, _ = client
    assert c.get("/conflicts").json() == []


@needs_db
def test_restock_updates_ledger_once_and_requires_owner(client):
    c, pid = client
    path = f"/products/{pid}/restock"
    staff = c.post("/auth/login", json={"username": "staff", "password": "test-staff-password"}).json()
    staff_headers = {"Authorization": "Bearer " + staff["access_token"]}
    assert c.get("/products", headers=staff_headers).status_code == 200
    assert c.post(path, json={"quantity": 1}, headers=staff_headers).status_code == 403
    assert c.post(path, json={"quantity": 0}).status_code == 422
    before = c.get(f"/products/{pid}/stock").json()["stock"]
    body = {"quantity": 3, "note": "test delivery"}
    headers = {"Idempotency-Key": "delivery-1"}
    first = c.post(path, json=body, headers=headers)
    assert first.status_code == 201
    assert c.post(path, json=body, headers=headers).json() == first.json()
    assert c.post(path, json={"quantity": 2}, headers=headers).status_code == 409
    assert c.get(f"/products/{pid}/stock").json()["stock"] == before + 3
    stock = next(row["on_hand"] for row in c.get("/products").json() if row["id"] == pid)
    assert stock == before + 3
    events = c.get(f"/products/{pid}/events").json()["events"]
    assert [row["note"] for row in events if row["id"] == first.json()["event_id"]] == ["test delivery"]


@needs_db
def test_suggestion_seed_generation_and_owner_approval(client):
    from datetime import datetime, timezone
    from intelligence.suggest import generate

    c, _ = client
    with db._pool.connection() as conn:
        conn.execute((DB_DIR / "demo_suggestions.sql").read_text(encoding="utf-8"))
        assert generate(conn, datetime.now(timezone.utc)) == 1
        assert generate(conn, datetime.now(timezone.utc)) == 0
    suggestions = c.get("/suggestions").json()
    assert len(suggestions) == 1
    suggestion = suggestions[0]
    assert suggestion["whatif_result"]["rs_saved"] == "450.00"
    assert suggestion["whatif_result"]["after_cancellations"] == 5
    assert suggestion["whatif_result"]["before_cancellations"] == 10
    from datetime import timedelta

    product = next(row for row in c.get("/products").json() if row["sku"] == "DEMO-REPLAY")
    today = datetime.now(timezone.utc).date()
    body = {
        "rule": {"product_id": product["id"], "channel": "amazon", "kind": "reserve", "units": 2},
        "from": str(today - timedelta(days=5)), "to": str(today),
    }
    data = c.post("/whatif", json=body)
    assert data.status_code == 200
    assert data.json()["before"] == {"cancellations": 10, "lost_margin": "500.00"}
    assert data.json()["after"] == {"cancellations": 5, "lost_margin": "50.00"}
    assert data.json()["rs_saved"] == "450.00"
    invalid = c.post("/whatif", json={**body, "from": str(today + timedelta(days=1))})
    assert invalid.status_code == 422
    with db._pool.connection() as conn:
        assert conn.execute("SELECT count(*) AS n FROM allocation_rules").fetchone()["n"] == 0
    path = f"/suggestions/{suggestion['id']}"
    assert c.post(path + "/approve").status_code == 200
    assert c.post(path + "/approve").status_code == 200
    assert c.post(path + "/reject").status_code == 409
    with db._pool.connection() as conn:
        rows = conn.execute("SELECT channel, units, approved_by FROM allocation_rules WHERE active").fetchall()
        assert rows == [{"channel": "amazon", "units": 2, "approved_by": "owner"}]
