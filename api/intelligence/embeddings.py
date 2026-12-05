import math
import os

import httpx

DIMENSIONS = 384


def embed(texts: list[str]) -> list[list[float]]:
    url = os.environ["RAG_EMBEDDING_URL"]
    with httpx.Client(timeout=30, trust_env=False) as client:
        response = client.post(url.rstrip("/") + "/embed", json={"texts": texts})
        response.raise_for_status()
    vectors = response.json()["embeddings"]
    if len(vectors) != len(texts):
        raise ValueError("Embedding service returned the wrong batch size")
    for vector in vectors:
        if len(vector) != DIMENSIONS or not all(
            isinstance(value, (int, float)) and math.isfinite(value) for value in vector
        ) or not any(vector):
            raise ValueError("Embedding service returned an invalid vector")
    return vectors


def vector_text(vector: list[float]) -> str:
    return "[" + ",".join(str(x) for x in vector) + "]"
