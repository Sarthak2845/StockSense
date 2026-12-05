from datetime import date

from offers import Substitute, draft_message


def test_substitute_is_offered_first():
    text = draft_message("AMZ-1", "8-inch round cake tin", Substitute(3, "TIN-LOAF", "Non-stick loaf tin"), date(2026, 12, 9))
    assert "AMZ-1" in text and "Non-stick loaf tin (TIN-LOAF)" in text
    assert "back in stock" not in text


def test_restock_date_when_no_substitute():
    text = draft_message("WEB-2", "Bread kit", None, date(2026, 12, 9))
    assert "back in stock by 09 Dec 2026" in text


def test_notify_when_nothing_is_known():
    text = draft_message(None, "Bread kit", None, None)
    assert text.startswith("Sorry, we could not fulfil your order for Bread kit")
    assert "notify you" in text
