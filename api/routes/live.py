import asyncio
import json
import time

import psycopg
from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect

from auth import token_claims
from db import database_url

router = APIRouter()


async def relay(socket, conn, remaining):
    async with asyncio.timeout(remaining):
        async for notice in conn.notifies():
            await socket.send_text(notice.payload)


@router.websocket("/ws")
async def updates(socket: WebSocket):
    await socket.accept()
    try:
        async with asyncio.timeout(5):
            message = await socket.receive_text()
            if len(message) > 4096:
                raise ValueError("auth message too large")
            claims = token_claims(json.loads(message)["token"])
    except WebSocketDisconnect:
        return
    except (ValueError, TypeError, KeyError, TimeoutError, HTTPException):
        await socket.close(code=4401)
        return

    async def watch_disconnect():
        while (await socket.receive())["type"] != "websocket.disconnect":
            pass

    try:
        async with await psycopg.AsyncConnection.connect(database_url(), autocommit=True, connect_timeout=5) as conn:
            await conn.execute("LISTEN dashboard_updates")
            await socket.send_json({"type": "ready"})
            tasks = {
                asyncio.create_task(relay(socket, conn, max(claims["exp"] - time.time(), 0))),
                asyncio.create_task(watch_disconnect()),
            }
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
    except WebSocketDisconnect:
        return
    except TimeoutError:
        await socket.close(code=4401)
    except (psycopg.Error, KeyError):
        await socket.close(code=1013)
