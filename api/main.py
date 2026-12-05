"""StockSense dashboard API and same-origin dashboard."""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.staticfiles import StaticFiles

import auth
import db
from routes import analytics, ask, conflicts, drifts, live, offers, products, suggestions, whatif


@asynccontextmanager
async def lifespan(_app: FastAPI):
    pool = db.open_pool()
    try:
        pool.wait(timeout=15)
        auth.seed_users(pool)
        yield
    finally:
        db.close_pool()


app = FastAPI(title="StockSense API", version="0.1.0", lifespan=lifespan)
app.include_router(products.router, dependencies=[Depends(auth.require_user)])
app.include_router(conflicts.router, dependencies=[Depends(auth.require_user)])
app.include_router(auth.router)
app.include_router(live.router)
app.include_router(suggestions.router)
app.include_router(whatif.router)
app.include_router(ask.router)
app.include_router(drifts.router)
app.include_router(analytics.router)
app.include_router(offers.router)


@app.get("/health", tags=["meta"])
def health() -> dict:
    return {"status": "ok"}


app.mount("/", StaticFiles(directory=Path(__file__).resolve().parents[1] / "dashboard", html=True), name="dashboard")
