"""Private CPU service that encodes English text for the RAG index."""

from contextlib import asynccontextmanager
import os

from fastapi import FastAPI
from pydantic import BaseModel, Field, StringConstraints
from typing import Annotated

MODEL = "sentence-transformers/all-MiniLM-L6-v2"
REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"


@asynccontextmanager
async def lifespan(app):
    import torch
    from transformers import AutoModel, AutoTokenizer

    torch.set_num_threads(int(os.getenv("RAG_EMBEDDING_THREADS", "2")))
    model_path = os.getenv("RAG_MODEL_PATH", MODEL)
    app.state.tokenizer = AutoTokenizer.from_pretrained(model_path, revision=REVISION)
    app.state.model = AutoModel.from_pretrained(
        model_path, revision=REVISION, use_safetensors=True, trust_remote_code=False,
    ).eval()
    yield


app = FastAPI(title="StockSense embedding service", lifespan=lifespan)


class Batch(BaseModel):
    texts: list[Annotated[str, StringConstraints(min_length=1, max_length=16000)]] = Field(min_length=1, max_length=64)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/embed")
def encode(batch: Batch):
    import torch
    from torch.nn.functional import normalize

    tokens = app.state.tokenizer(batch.texts, padding=True, truncation=True, max_length=256, return_tensors="pt")
    with torch.inference_mode():
        states = app.state.model(**tokens).last_hidden_state
        mask = tokens["attention_mask"].unsqueeze(-1)
        pooled = (states * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1)
        vectors = normalize(pooled, p=2, dim=1)
    return {"embeddings": vectors.tolist()}
