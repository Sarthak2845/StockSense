"""Backfill and refresh the RAG index with stable source IDs."""

import argparse
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import time

import httpx
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from db import database_url
from intelligence.documents import BUILDERS, QUERIES, policy_documents
from intelligence.embeddings import embed, vector_text

BATCH = 48
INDEX_LOCK = 56907004
log = logging.getLogger(__name__)


def fingerprint(document):
    raw = json.dumps([document.content, document.metadata], sort_keys=True, ensure_ascii=False)
    return sha256(("all-MiniLM-L6-v2:" + raw).encode()).hexdigest()


def write_batch(conn, source_type, documents, encoder=embed):
    if not documents:
        return 0
    existing = conn.execute(
        "SELECT source_id, fingerprint FROM rag_docs WHERE source_type = %s AND source_id = ANY(%s)",
        (source_type, [doc.source_id for doc in documents]),
    ).fetchall()
    indexed = {row["source_id"]: row["fingerprint"] for row in existing}
    changes = [(doc, fingerprint(doc)) for doc in documents]
    changes = [(doc, digest) for doc, digest in changes if indexed.get(doc.source_id) != digest]
    if not changes:
        return 0
    vectors = encoder([doc.content for doc, _ in changes])
    with conn.transaction(), conn.cursor() as cursor:
        cursor.executemany(
            """INSERT INTO rag_docs (source_type, source_id, content, metadata, fingerprint, embedding)
               VALUES (%s, %s, %s, %s, %s, %s::vector)
               ON CONFLICT (source_type, source_id) DO UPDATE SET content = EXCLUDED.content,
                   metadata = EXCLUDED.metadata, fingerprint = EXCLUDED.fingerprint, embedding = EXCLUDED.embedding""",
            [(source_type, doc.source_id, doc.content, Jsonb(doc.metadata), digest, vector_text(vector))
             for (doc, digest), vector in zip(changes, vectors, strict=True)],
        )
    return len(changes)


def run_index(conn, directory, encoder=embed):
    if not conn.execute("SELECT pg_try_advisory_lock(%s) AS locked", (INDEX_LOCK,)).fetchone()["locked"]:
        return 0
    try:
        count = 0
        for kind, query in QUERIES.items():
            last = 0
            while rows := conn.execute(query, (last, BATCH)).fetchall():
                count += write_batch(conn, kind, [BUILDERS[kind](row) for row in rows], encoder)
                last = rows[-1]["id"]
        policies = list(policy_documents(directory))
        for offset in range(0, len(policies), BATCH):
            count += write_batch(conn, "policy", policies[offset:offset + BATCH], encoder)
        conn.execute("DELETE FROM rag_docs WHERE source_type = 'policy' AND NOT (source_id = ANY(%s))",
                     ([doc.source_id for doc in policies],))
        return count
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (INDEX_LOCK,))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    directory = Path(os.getenv("RAG_POLICY_DIR", Path(__file__).resolve().parents[2] / "docs" / "policies"))
    logging.basicConfig(level=logging.INFO)
    while True:
        try:
            with psycopg.connect(database_url(), autocommit=True, row_factory=dict_row, connect_timeout=5) as conn:
                log.info("Indexed %d changed RAG records", run_index(conn, directory))
        except (psycopg.Error, httpx.HTTPError, OSError, ValueError):
            if args.once:
                raise
            log.exception("RAG indexing failed")
        if args.once:
            return
        time.sleep(60)


if __name__ == "__main__":
    main()
