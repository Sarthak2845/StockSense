import os
from typing import Literal

import httpx
import psycopg
from fastapi import APIRouter, Depends, HTTPException
from psycopg.rows import dict_row
from pydantic import BaseModel, Field, field_validator

from auth import require_user
from intelligence.rag_answer import answer, source, SOURCE_COLUMNS

router = APIRouter(prefix="/ask", tags=["intelligence"], dependencies=[Depends(require_user)])


def reader_conn():
    url = os.getenv("RAG_DATABASE_URL")
    if not url:
        raise HTTPException(503, "The assistant is not configured.")
    try:
        with psycopg.connect(url, row_factory=dict_row, autocommit=True, connect_timeout=5) as conn:
            if conn.execute("SELECT current_user AS name").fetchone()["name"] != "stocksense_rag_reader":
                raise HTTPException(503, "The assistant requires its dedicated read-only database account.")
            yield conn
    except psycopg.Error as exc:
        raise HTTPException(503, "The assistant database is unavailable.") from exc


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    language: Literal["en", "hi", "mr"] | None = None

    @field_validator("question", mode="before")
    @classmethod
    def trim(cls, value):
        return value.strip() if isinstance(value, str) else value


@router.post("")
def ask(body: Question, conn=Depends(reader_conn)) -> dict:
    try:
        language = body.language
        if language is None:
            language = "hi" if any("\u0900" <= x <= "\u097f" for x in body.question) else "en"
        with conn.transaction():
            conn.execute("SET TRANSACTION READ ONLY")
            return answer(conn, body.question, language)
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise HTTPException(503, "The embedding service is unavailable.") from exc


@router.get("/sources/{kind}/{source_id}")
def source_details(kind: Literal["event", "conflict", "drift", "policy"], source_id: str, conn=Depends(reader_conn)) -> dict:
    row = conn.execute(f"SELECT {SOURCE_COLUMNS} FROM rag_docs WHERE source_type = %s AND source_id = %s",
                       (kind, source_id)).fetchone()
    if not row:
        raise HTTPException(404, "Source is not indexed yet.")
    return {**source(row), "content": row["content"]}
