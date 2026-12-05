"""Build short searchable records without copying customer or webhook payloads."""

from dataclasses import dataclass
from pathlib import Path
import re


@dataclass(frozen=True)
class Document:
    source_type: str
    source_id: str
    content: str
    metadata: dict


QUERIES = {
    "event": """
        SELECT e.id, p.sku, e.type, e.channel, e.quantity, e.order_id, e.recorded_at
        FROM events e JOIN products p ON p.id = e.product_id
        WHERE e.id > %s ORDER BY e.id LIMIT %s""",
    "conflict": """
        SELECT c.id, c.reason, c.scores, c.created_at, p.sku,
               l.id AS loser_event, l.order_id AS loser_order, l.channel AS loser_channel,
               w.id AS winner_event, w.order_id AS winner_order, w.channel AS winner_channel
        FROM conflicts c JOIN products p ON p.id = c.product_id
        LEFT JOIN events l ON l.id = c.loser_event
        LEFT JOIN events w ON w.id = c.winner_event
        WHERE c.id > %s ORDER BY c.id LIMIT %s""",
    "drift": """
        SELECT d.id, p.sku, d.channel, d.ours, d.theirs, d.resolved, d.detected_at
        FROM drifts d JOIN products p ON p.id = d.product_id
        WHERE d.id > %s ORDER BY d.id LIMIT %s""",
}


def event_doc(row):
    order = f" for order {row['order_id']}" if row["order_id"] else ""
    channel = row["channel"] or "internal"
    sentence = (f"Event {row['id']} recorded a {row['type']} of {row['quantity']:+d} units of "
                f"{row['sku']} on the {channel} channel{order} at {row['recorded_at'].isoformat()}.")
    return Document("event", str(row["id"]), sentence, {
        "sku": row["sku"], "channel": channel, "event_type": row["type"], "quantity": row["quantity"],
        "orders": [row["order_id"]] if row["order_id"] else [],
    })


def conflict_doc(row):
    candidates = (row["scores"] or {}).get("candidates") or []
    scores = {str(item["event_id"]): item.get("score") for item in candidates
              if isinstance(item, dict) and "event_id" in item}
    loser = row["loser_order"] or "unknown order"
    winner = row["winner_order"] or "no recorded winner"
    score = ", ".join(f"event {key}: {value}" for key, value in scores.items())
    text = (f"Conflict {row['id']} for {row['sku']} at {row['created_at'].isoformat()} cancelled "
            f"{loser} ({row['loser_channel'] or 'unknown channel'}; event {row['loser_event']}) "
            f"and kept {winner} (event {row['winner_event']})"
            + (f" with scores {score}" if score else "") + f": {row['reason']}")
    return Document("conflict", str(row["id"]), text, {
        "sku": row["sku"], "channel": row["loser_channel"],
        "orders": [value for value in (row["loser_order"], row["winner_order"]) if value],
        "loser": row["loser_order"], "winner": row["winner_order"], "scores": scores,
        "reason": row["reason"], "loser_event": row["loser_event"], "winner_event": row["winner_event"],
    })


def drift_doc(row):
    status = "resolved" if row["resolved"] else "unresolved"
    text = (f"Drift {row['id']} for {row['sku']} on {row['channel']} reported {row['theirs']} marketplace "
            f"units versus {row['ours']} in StockSense at {row['detected_at'].isoformat()} and is {status}.")
    return Document("drift", str(row["id"]), text, {
        "sku": row["sku"], "channel": row["channel"], "ours": row["ours"],
        "theirs": row["theirs"], "resolved": bool(row["resolved"]),
    })


BUILDERS = {"event": event_doc, "conflict": conflict_doc, "drift": drift_doc}


def policy_documents(directory: Path):
    """Index one evidence chunk per H2 heading in the maintained policy pages."""
    files = sorted(directory.glob("*.md"))
    if not files:
        raise ValueError(f"No policy pages at {directory}")
    for path in files:
        for chunk in re.split(r"(?m)^## ", path.read_text(encoding="utf-8"))[1:]:
            heading, body = chunk.split("\n", 1)
            key, title = heading.split(" | ", 1)
            lines = [line.strip() for line in body.splitlines() if line.strip()]
            url = re.fullmatch(r"\[Source\]\((https://[^)]+)\)", lines[3]) if len(lines) == 4 else None
            if len(lines) != 4 or not url or not lines[1].startswith("Hindi — ") or not lines[2].startswith("Marathi — "):
                raise ValueError(f"Malformed policy chunk {path.name}/{key}")
            yield Document("policy", f"{path.stem}-{key}", lines[0], {
                "title": title, "channel": path.stem, "url": url[1],
                "hi": lines[1].removeprefix("Hindi — "), "mr": lines[2].removeprefix("Marathi — "),
            })
