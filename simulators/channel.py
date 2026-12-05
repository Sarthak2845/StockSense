"""Local marketplace stock and HTTP-triggered test scenarios."""

import asyncio
import os
import sqlite3
import uuid
from argparse import Namespace
from contextlib import asynccontextmanager, closing
from typing import Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

import send

Channel = Literal["amazon", "flipkart", "website", "counter"]


def stock_db():
    db = sqlite3.connect(os.getenv("CHANNEL_STOCK_DB", "channel-stock.sqlite3"), timeout=2)
    db.execute("PRAGMA synchronous = NORMAL")
    return db


@asynccontextmanager
async def lifespan(_app):
    with closing(stock_db()) as db, db:
        db.execute("PRAGMA journal_mode = WAL")
        db.execute("""CREATE TABLE IF NOT EXISTS stock (
            channel TEXT, sku TEXT, quantity INTEGER NOT NULL, version INTEGER NOT NULL,
            PRIMARY KEY (channel, sku))""")
    yield


app = FastAPI(title="StockSense channel simulators", lifespan=lifespan)


class Stock(BaseModel):
    quantity: int = Field(ge=0, le=2_147_483_647, strict=True)
    version: int | None = Field(default=None, ge=0, le=9_007_199_254_740_991, strict=True)


class Chaos(BaseModel):
    scenario: Literal["duplicates", "last_unit_race", "delay", "out_of_order", "drift"]
    sku: str
    quantity: int = Field(default=0, ge=0, le=2_147_483_647)
    delay_seconds: float = Field(default=0.5, ge=0, le=10)
    repeats: int = Field(default=5, ge=2, le=20)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/{channel}/stock")
def get_stock(channel: Channel):
    with closing(stock_db()) as db:
        return {sku: quantity for sku, quantity in db.execute(
            "SELECT sku, quantity FROM stock WHERE channel = ? ORDER BY sku", (channel,)
        )}


def update_stock(channel, sku, stock):
    if not sku or len(sku) > 100:
        raise HTTPException(422, "invalid SKU")
    with closing(stock_db()) as db, db:
        if stock.version is None:
            db.execute(
                """INSERT INTO stock VALUES (?, ?, ?, -1)
                   ON CONFLICT(channel, sku) DO UPDATE SET quantity = excluded.quantity""",
                (channel, sku, stock.quantity),
            )
        else:
            db.execute(
                """INSERT INTO stock VALUES (?, ?, ?, ?)
                   ON CONFLICT(channel, sku) DO UPDATE SET quantity = excluded.quantity, version = excluded.version
                   WHERE excluded.version >= stock.version""", (channel, sku, stock.quantity, stock.version),
            )
        quantity, version = db.execute(
            "SELECT quantity, version FROM stock WHERE channel = ? AND sku = ?", (channel, sku)
        ).fetchone()
    return {"sku": sku, "quantity": quantity, "version": version}


@app.put("/{channel}/stock/{sku}")
def put_stock(channel: Channel, sku: str, stock: Stock):
    return update_stock(channel, sku, stock)


@app.post("/{channel}/chaos")
async def chaos(channel: Channel, body: Chaos):
    if body.sku not in send.PRICES:
        raise HTTPException(422, "unknown demo SKU")
    if body.scenario == "drift":
        return await asyncio.to_thread(update_stock, channel, body.sku, Stock(quantity=body.quantity))

    env = send.load_env()
    sender = send.Sender(os.getenv("INTAKE_URL", "http://127.0.0.1:8080"), env)
    run = f"sim-{uuid.uuid4().hex}"
    if body.scenario == "last_unit_race":
        await asyncio.to_thread(send.run_race, Namespace(race=body.sku, seed=None), sender, run)
    elif body.scenario == "out_of_order":
        # Use the website's cancel format to deliver a cancel before its sale.
        if channel != "website":
            raise HTTPException(422, "out_of_order uses the website channel")
        path, sale = send.build_sale(channel, run, 1, body.sku, 1)
        cancel = {**sale, "topic": "orders/cancelled", "webhook_id": f"{run}-cancel"}
        await asyncio.to_thread(sender.send, channel, path, cancel)
        await asyncio.sleep(body.delay_seconds)
        await asyncio.to_thread(sender.send, channel, path, sale)
    else:
        path, sale = send.build_sale(channel, run, 1, body.sku, 1)
        if body.scenario == "delay":
            await asyncio.sleep(body.delay_seconds)
        for _ in range(body.repeats if body.scenario == "duplicates" else 1):
            await asyncio.to_thread(sender.send, channel, path, sale)
    return {"run_id": run, "scenario": body.scenario, "responses": dict(sender.statuses)}
