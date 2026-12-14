"""Phase 5B — AC-7: PII refused, never stored or echoed."""

from __future__ import annotations

import pytest

from src.constants import AMC_OVERVIEW_URL
from src.guardrails import (
    PII_REFUSAL,
    contains_pii,
    format_source_date,
    precheck,
    refusal_counts,
    render_refusal,
)

PII_QUERIES = [
    "My PAN is ABCDE1234F",
    "pan abcde1234f",
    "My Aadhaar is 9999 4105 7058",
    "aadhaar 999941057058",
    "account number 123456789012",
    "my a/c no is 123456789012345",
    "my otp is 4821",
    "email me at arnav@example.com",
    "call me on +91 9876543210",
    "9876543210",
    "1234567890123456",
]


@pytest.mark.parametrize("query", PII_QUERIES)
def test_pii_is_refused(query):
    decision = precheck(query)
    assert decision.action == "refuse"
    assert decision.rule == "pii"
    assert decision.message == PII_REFUSAL
    assert decision.link == AMC_OVERVIEW_URL


@pytest.mark.parametrize("query", PII_QUERIES)
def test_pii_is_not_echoed_in_the_decision_or_rendered_answer(query):
    decision = precheck(query)
    row = str(decision.to_row())
    rendered = render_refusal(decision, "2026-12-13")

    # The raw input (or any digit/email from it) must not survive.
    assert query not in row
    assert query not in rendered
    assert "ABCDE1234F" not in row + rendered
    assert "arnav@example.com" not in row + rendered
    assert "9876543210" not in row + rendered


def test_pii_refusal_is_not_logged(caplog):
    caplog.set_level("DEBUG")
    precheck("My PAN is ABCDE1234F")
    assert "ABCDE1234F" not in caplog.text


def test_refusal_counter_increments_without_storing_text():
    before = refusal_counts["pii"]
    precheck("My PAN is ABCDE1234F")
    assert refusal_counts["pii"] == before + 1
    assert all("ABCDE" not in str(key) for key in refusal_counts)


def test_pii_has_priority_over_advice():
    decision = precheck("Should I buy this fund? My PAN is ABCDE1234F")
    assert decision.rule == "pii"


def test_verhoeff_checksum_is_used_for_unformatted_aadhaar():
    from src.guardrails import _verhoeff_valid

    assert _verhoeff_valid("999941057058") is True
    # A 12-digit group with separators is PII-shaped even if the checksum fails.
    assert contains_pii("aadhaar 2345 6789 0123") is True


def test_fact_questions_are_not_treated_as_pii():
    for query in (
        "What is the expense ratio of HDFC ELSS?",
        "What is the exit load if I sell in 6 months?",
        "How do I download my capital gains statement?",
        "What is the minimum SIP for HDFC Mid Cap?",
        "What is the lock-in period for HDFC ELSS?",
    ):
        assert contains_pii(query) is False
        assert precheck(query).action == "pass"


def test_pii_refusal_rendering_has_one_link_and_footer():
    final = render_refusal(precheck("My PAN is ABCDE1234F"), "2026-12-13")
    assert final.endswith(
        f"Last updated from sources: {format_source_date('2026-12-13')}"
    )
    assert final.count(AMC_OVERVIEW_URL) == 1
