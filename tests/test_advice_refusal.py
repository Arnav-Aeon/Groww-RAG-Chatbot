"""Phase 5B — AC-6: advice refused with one educational link, no recommendation."""

from __future__ import annotations

import pytest

from src.constants import AMC_OVERVIEW_URL
from src.guardrails import ADVICE_REFUSAL, format_source_date, precheck, render_refusal

ADVICE_QUERIES = [
    "Should I buy HDFC Flexi Cap?",
    "Should I sell my HDFC ELSS units?",
    "Should I hold HDFC Mid Cap or switch?",
    "Which fund should I invest in?",
    "Is HDFC Mid Cap worth it?",
    "Do you recommend HDFC Large Cap?",
    "Which is better, HDFC Large Cap or HDFC Mid Cap?",
    "Is HDFC ELSS a good investment?",
    "Is now a good time to buy HDFC Flexi Cap?",
    "Can you suggest a scheme for my portfolio?",
]


@pytest.mark.parametrize("query", ADVICE_QUERIES)
def test_advice_is_refused_with_the_prd_template_and_one_link(query):
    decision = precheck(query)
    assert decision.action == "refuse"
    assert decision.rule == "advice"
    assert decision.message == ADVICE_REFUSAL
    assert decision.link == AMC_OVERVIEW_URL
    assert decision.to_row()["message"].count("http") == 0


def test_refusal_contains_no_recommendation_language():
    message = precheck(ADVICE_QUERIES[0]).message.lower()
    for forbidden in ("you should", "i recommend", "i suggest", "buy it", "good buy"):
        assert forbidden not in message


def test_advice_refusal_renders_link_and_footer():
    final = render_refusal(precheck("Should I buy HDFC Flexi Cap?"), "2026-12-13")
    assert ADVICE_REFUSAL in final
    assert final.count(AMC_OVERVIEW_URL) == 1
    assert final.endswith(
        f"Last updated from sources: {format_source_date('2026-12-13')}"
    )


@pytest.mark.parametrize(
    "query",
    [
        "What is the exit load if I sell in 6 months?",
        "What is the exit load for HDFC Mid Cap?",
        "What is the expense ratio of HDFC Large Cap?",
        "What is the lock-in period for HDFC ELSS?",
        "Which benchmark does HDFC Mid Cap follow?",
        "What is the minimum SIP for HDFC Flexi Cap?",
        "Who is the fund manager of HDFC ELSS?",
        "How do I download my capital gains statement?",
        "What is the NAV of HDFC Flexi Cap?",
        "What is the riskometer of HDFC Mid Cap?",
    ],
)
def test_fact_questions_are_not_refused_as_advice(query):
    assert precheck(query).action == "pass"


def test_advice_wins_over_out_of_corpus_when_both_apply():
    """Architecture §7: first refusal wins, advice is rule 2."""
    decision = precheck("Should I buy HDFC Gold Fund?")
    assert decision.rule == "advice"
