from dataclasses import asdict
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from psycopg import Connection
from pydantic import BaseModel, Field, model_validator

from auth import require_owner
from db import get_conn
from intelligence.history import load_history
from intelligence.replay import Rule

router = APIRouter(tags=["intelligence"], dependencies=[Depends(require_owner)])


class TrialRule(BaseModel):
    product_id: int = Field(gt=0, le=2_147_483_647, strict=True)
    channel: str = Field(min_length=1, max_length=64)
    units: int = Field(ge=0, le=2_147_483_647, strict=True)
    kind: Literal["reserve", "cap"] = "reserve"


class Trial(BaseModel):
    rule: TrialRule
    start_date: date = Field(alias="from")
    end_date: date = Field(alias="to")

    @model_validator(mode="after")
    def validate_dates(self):
        if not self.start_date <= self.end_date < date.max or (self.end_date - self.start_date).days >= 366:
            raise ValueError("Choose an inclusive date range of at most 366 days.")
        return self


@router.post("/whatif")
def whatif(trial: Trial, conn: Connection = Depends(get_conn)) -> dict:
    rule = Rule(**trial.rule.model_dump())
    start = datetime.combine(trial.start_date, time.min, timezone.utc)
    end = datetime.combine(trial.end_date + timedelta(days=1), time.min, timezone.utc)
    with conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        if not conn.execute("SELECT 1 FROM products WHERE id = %s", (rule.product_id,)).fetchone():
            raise HTTPException(404, "product not found")
        if not conn.execute("SELECT 1 FROM channels WHERE code = %s", (rule.channel,)).fetchone():
            raise HTTPException(404, "channel not found")
        history = load_history(conn, rule.product_id, start, end)
    before, after = history.run(), history.run(rule)
    return {
        "before": {**asdict(before), "lost_margin": str(before.lost_margin)},
        "after": {**asdict(after), "lost_margin": str(after.lost_margin)},
        "cancellations_avoided": before.cancellations - after.cancellations,
        "rs_saved": str(before.lost_margin - after.lost_margin),
        "events_replayed": len(history.events),
    }
