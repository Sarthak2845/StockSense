from datetime import datetime, timezone
from decimal import Decimal

from intelligence.replay import Event, Result, Rule, replay

NOW = datetime.now(timezone.utc)


def event(id, kind, units, channel=None, order=None, margin=0):
    return Event(id, NOW, 1, kind, units, channel, order, Decimal(margin))


def test_reserving_two_units_avoids_one_cancellation_and_saves_margin():
    events = [
        event(1, "restock", 2),
        event(2, "sale", -2, "counter", "POS-1", 5),
        event(3, "sale", -1, "amazon", "AMZ-1", 50),
        event(4, "sale", -1, "amazon", "AMZ-2", 50),
    ]
    assert replay(events, []) == Result(2, Decimal(100))
    assert replay(events, [Rule(1, "amazon", 2)]) == Result(1, Decimal(10))


def test_return_of_rejected_sale_does_not_create_inventory():
    events = [
        event(3, "sale", -1, "counter", "POS-2", 15),
        event(1, "sale", -2, "counter", "POS-1", 5),
        event(2, "return", 2, "counter", "POS-1"),
    ]
    assert replay(events, [], {1: 1}) == Result(1, Decimal(10))


def test_external_cancel_releases_previous_order_and_suppresses_a_later_sale_for_it():
    events = [
        event(1, "cancel", 2, "website", "WEB-1"),
        event(2, "sale", -2, "website", "WEB-1", 50),
        event(3, "adjust", -1),
        event(4, "sale", -1, "counter", "POS-1", 5),
    ]
    assert replay(events, [], {1: 0}, {(1, "website", "WEB-1"): 2}) == Result(0, Decimal(0))


def test_daily_cap_counts_accepted_units_and_resets_on_the_next_utc_day():
    from dataclasses import replace
    from datetime import timedelta

    events = [
        event(1, "restock", 10),
        event(2, "sale", -2, "counter", "POS-1", 5),
        event(3, "return", 2, "counter", "POS-1"),
        event(4, "sale", -1, "counter", "POS-2", 6),
        replace(event(5, "sale", -1, "counter", "POS-3", 7), occurred_at=NOW + timedelta(days=1)),
    ]
    assert replay(events, [Rule(1, "counter", 2, kind="cap")]) == Result(1, Decimal(6))
