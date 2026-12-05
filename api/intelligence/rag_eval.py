"""Score ten fixture questions against live /ask and its source links."""

import json
import os
from pathlib import Path
import sys

import httpx
import psycopg

from db import database_url


def expected_sources():
    with psycopg.connect(database_url()) as conn:
        aliases = {}
        for event, external in conn.execute(
            "SELECT id, external_event_id FROM events WHERE external_event_id IN ('rag-eval-open', 'rag-eval-reversal')"
        ):
            aliases[f"event:{external}"] = f"event:{event}"
        conflict = conn.execute(
            "SELECT c.id FROM conflicts c JOIN events e ON e.id = c.loser_event WHERE e.external_event_id = 'rag-eval-loser'"
        ).fetchone()
        drift = conn.execute(
            "SELECT d.id FROM drifts d JOIN products p ON p.id = d.product_id WHERE p.sku = 'RAG-EVAL-KIT' AND d.channel = 'flipkart'"
        ).fetchone()
        if not conflict or not drift or len(aliases) != 2:
            raise RuntimeError("Load db/rag_eval.sql before running the evaluation.")
        aliases["conflict:eval"] = f"conflict:{conflict[0]}"
        aliases["drift:eval"] = f"drift:{drift[0]}"
        return aliases


def evaluate(client, cases, aliases):
    correct = 0
    for i, case in enumerate(cases, 1):
        response = client.post("/ask", json={"question": case["question"], "language": case["language"]})
        response.raise_for_status()
        result = response.json()
        actual = {f"{src['type']}:{src['id']}" for src in result["sources"]}
        expected = {aliases.get(key, key) for key in case["sources"]}
        addresses = {(source["type"], source["id"]) for source in result["sources"]}
        links_work = all(client.get(f"/ask/sources/{kind}/{key}").is_success for kind, key in sorted(addresses))
        passed = (case["contains"].casefold() in result["answer"].casefold() and actual == expected and links_work
                  and ("mode" not in case or result["mode"] == case["mode"]))
        correct += passed
        print_result(f"{'PASS' if passed else 'FAIL'} {i:02d} {case['question']} | {', '.join(sorted(actual)) or 'no sources'}")
        if not passed:
            print_result(f"  Expected {sorted(expected)} and {case['contains']!r}; got {result['answer']!r}")
    return correct


def print_result(line):
    encoding = sys.stdout.encoding or "utf-8"
    print(line.encode(encoding, errors="backslashreplace").decode(encoding))


def main():
    cases = json.loads((Path(__file__).resolve().parents[2] / "docs" / "rag-eval.json").read_text(encoding="utf-8"))
    aliases = expected_sources()
    with httpx.Client(base_url=os.getenv("RAG_EVAL_API", "http://127.0.0.1:8000"), timeout=55, trust_env=False) as client:
        login = client.post("/auth/login", json={"username": os.getenv("DASHBOARD_OWNER_USER", "owner"),
                                                "password": os.environ["DASHBOARD_OWNER_PASSWORD"]})
        login.raise_for_status()
        client.headers["Authorization"] = "Bearer " + login.json()["access_token"]
        client.get("/products").raise_for_status()
        correct = evaluate(client, cases, aliases)
    print(f"RAG evaluation: {correct}/{len(cases)} (target 9/10)")
    return int(correct < 9)


if __name__ == "__main__":
    raise SystemExit(main())
