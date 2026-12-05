"""Measure a signed sale reaching an authenticated socket and all four channels."""

import asyncio
import json
import time
import urllib.request
import uuid

import websockets

import send
from race_gate import post


def get(url, token=None):
    headers = {"Authorization": "Bearer " + token} if token else {}
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=2) as response:
        return json.load(response)


async def main():
    env = send.load_env()
    host = f"127.0.0.1:{env.get('API_PORT', '8000')}"
    api = f"http://{host}"
    channel_host = f"http://127.0.0.1:{env.get('CHANNEL_PORT', '8010')}"
    token = post(api + "/auth/login", {
        "username": env.get("DASHBOARD_OWNER_USER", "owner"),
        "password": env.get("DASHBOARD_OWNER_PASSWORD", ""),
    })["access_token"]
    sku = "TIN-8IN"
    product = next(row for row in get(api + "/products", token) if row["sku"] == sku)
    run = f"live-{uuid.uuid4().hex[:12]}"
    opening = post(f"{api}/products/{product['id']}/restock", {"quantity": 1}, token, run)["on_hand"]
    await asyncio.wait_for(wait_for_channels(channel_host, sku, opening), 10)
    sender = send.Sender(f"http://127.0.0.1:{env.get('INTAKE_PORT', '8080')}", env)
    channel = "website"
    path, body = send.build_sale(channel, run, 1, sku, 1)

    async with websockets.connect(f"ws://{host}/ws") as socket:
        await socket.send(json.dumps({"token": token}))
        ready = json.loads(await asyncio.wait_for(socket.recv(), 5))
        if ready["type"] != "ready":
            raise RuntimeError(f"Dashboard socket did not subscribe: {ready}")
        started = time.monotonic()
        stock_update = asyncio.create_task(wait_for_stock(socket, product["id"], opening - 1))
        delivered = asyncio.create_task(wait_for_channels(channel_host, sku, opening - 1))
        try:
            if await asyncio.to_thread(sender.send, channel, path, body) != 202:
                raise RuntimeError("Signed sale did not reach intake")
            stock_at, channel_at = await asyncio.wait_for(asyncio.gather(stock_update, delivered), 2)
        finally:
            for task in (stock_update, delivered):
                task.cancel()
            await asyncio.gather(stock_update, delivered, return_exceptions=True)
    stock_ms, channel_ms = (stock_at - started) * 1000, (channel_at - started) * 1000
    if max(stock_ms, channel_ms) >= 2000:
        raise RuntimeError(f"Live update exceeded 2 s: socket {stock_ms:.0f} ms, channels {channel_ms:.0f} ms")
    print(f"LIVE GATE PASSED | Dashboard {stock_ms:.0f} ms | Four channels {channel_ms:.0f} ms")


async def wait_for_stock(socket, product, wanted):
    async for raw in socket:
        update = json.loads(raw)
        if update.get("type") == "stock_changed" and update["product_id"] == product and update["on_hand"] == wanted:
            return time.monotonic()
    raise RuntimeError("Socket closed without the stock change")


async def wait_for_channels(base, sku, wanted):
    while True:
        stocks = await asyncio.gather(*(asyncio.to_thread(get, f"{base}/{ch}/stock") for ch in send.CHANNELS))
        if all(stock.get(sku) == wanted for stock in stocks):
            return time.monotonic()
        await asyncio.sleep(0.05)


if __name__ == "__main__":
    asyncio.run(main())
