# Prototype demo

This walkthrough shows the dashboard and reconciliation features on a fresh local stack in about 8 minutes. It assumes the [Quick start](../README.md#quick-start) setup with `DEMO_DATA=true` in `.env`.

## Start a fresh stack

`DEMO_DATA` and the new database migration apply only to an empty database volume. This deletes the local database:

```sh
docker compose down -v
docker compose up -d --build --wait
```

Open http://127.0.0.1:8000/ and sign in with the owner account from `.env`.

## 1. Low-stock alerts (FR-6.6)

The **Stock board** opens with a **Restock soon** panel. A product is flagged when it is at or below its low-stock level, or when it has less than 3 days of cover at its 7-day sales rate. With the demo data, `KIT-BREAD` has 4 units and sells about 2 a day, so it shows about 2 days left. The **Days of cover** column shows the same figure for every product.

## 2. Time travel (FR-6.4)

Select `KIT-BREAD`. Drag the **Time travel** slider to the left, or type a moment such as yesterday 3:15 PM. The panel shows the stock at that moment, and the timeline shows only the events up to then. Select **Back to now** to return to live stock.

## 3. Last-unit race, conflict and soft-cancel offers (FR-4.5)

Start a race in which all four channels sell the last `TIN-8IN` at once:

```sh
curl -X POST http://127.0.0.1:8010/amazon/chaos -H "Content-Type: application/json" -d '{"scenario": "last_unit_race", "sku": "TIN-8IN"}'
```

The stock board updates live. **Conflicts** shows one kept order and three cancelled ones, each with its reason and scores. **Offers** has a draft for each cancelled customer. Here it offers the similar, in-stock `TIN-LOAF`; when nothing similar is in stock, it offers a restock date instead. **Approve draft** only marks the draft ready to send. StockSense never messages customers on its own.

To repeat the race, restock `TIN-8IN` by 1 from its timeline first.

## 4. Reconciliation and one-click fix (FR-5.1, FR-5.2)

Make Flipkart show the wrong stock for `NOZ-SET24`:

```sh
curl -X POST http://127.0.0.1:8010/flipkart/chaos -H "Content-Type: application/json" -d '{"scenario": "drift", "sku": "NOZ-SET24", "quantity": 7}'
```

Open **Channels** and select **Check channels now**. The difference appears: Flipkart shows 7 and StockSense says 20. Select **Push 20 to flipkart**. The drift closes, and http://127.0.0.1:8010/flipkart/stock shows 20 again. The `reconcile` service also runs this check at startup and then every `RECONCILE_INTERVAL_SEC` seconds (default: daily).

## 5. Profit and top customers (FR-6.5)

Open **Profit**. The totals and per-channel table count only kept sales: sale price minus cost price, with cancelled order lines excluded. The three orders cancelled in step 3 are therefore missing, and the race winner is included. Switch **Group by** to **Order** to see each order, and **Last** to change the period. **Top customers** lists customers by lifetime value with their orders in the period.

## What it does not cover yet

- Nginx in front of 3 intake nodes (#20), the k6 load test (#38), the chaos script (#39), and Prometheus and Grafana (#40).
- The channel simulators stand in for Amazon, Flipkart and the website. Offers are drafts only and are never sent.
- Reconciliation skips a listing while a stock push for it is still pending, and listings a channel has never received.
