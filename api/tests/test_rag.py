from pathlib import Path

from fastapi.testclient import TestClient

from intelligence.documents import conflict_doc, policy_documents
from intelligence.rag_answer import classify, localized, result, source, UNKNOWN
from main import app

POLICIES = Path(__file__).resolve().parents[2] / "docs" / "policies"


def test_policy_chunks_have_stable_source_keys_and_localized_text():
    rows = list(policy_documents(POLICIES))
    assert {row.source_id for row in rows} == {
        "amazon-fulfillment", "amazon-costs", "flipkart-returns", "flipkart-inventory", "website-states", "website-restock",
    }
    assert all(doc.metadata["url"].startswith("https://") and doc.metadata["hi"] and doc.metadata["mr"] for doc in rows)


def test_conflict_translation_preserves_source_identity_and_score():
    from datetime import datetime, timezone

    doc = conflict_doc({"id": 42, "created_at": datetime.now(timezone.utc), "sku": "TIN-8IN",
                        "loser_event": 4, "loser_order": "WEB-4521", "loser_channel": "website",
                        "winner_event": 5, "winner_order": "AMZ-5", "winner_channel": "amazon",
                        "scores": {"candidates": [{"event_id": 4, "score": 27}, {"event_id": 5, "score": 40}]},
                        "reason": "The Amazon order had the higher score."})
    row = vars(doc)
    assert "WEB-4521" in doc.content and "event 5: 40" in doc.content
    for lang, word in (("hi", "रद्द हुआ"), ("mr", "रद्द झाली")):
        answer = result(localized(row, lang), [source(row)], "extractive")
        assert word in answer["answer"] and "WEB-4521" in answer["answer"] and "40 / 27" in answer["answer"]
        assert answer["sources"] == [{"type": "conflict", "id": "42", "title": "Conflict 42"}]


def test_numeric_routes_choose_only_supported_intents():
    assert classify("How much margin was lost?") == "lost_margin"
    assert classify("How many orders were cancelled?") == "cancellation_count"
    assert classify("How many units of inventory were sold?") == "unknown"
    assert classify("TIN-8IN का कितना स्टॉक है?") == "stock"
    assert classify("WEB-4521 का रद्द झाली?") == "conflict"
    assert UNKNOWN["hi"] != UNKNOWN["mr"]


def test_ask_and_whatif_require_authentication():
    client = TestClient(app)
    assert client.post("/ask", json={"question": "Stock level"}).status_code == 401
    assert client.get("/ask/sources/event/1").status_code == 401
    assert client.post("/whatif", json={}).status_code == 401
