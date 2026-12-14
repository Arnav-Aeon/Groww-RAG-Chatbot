"""Phase 5B — AC-8: return comparison refused, linked to the scheme page."""

from __future__ import annotations

import pytest

from src.constants import ALLOWED_URLS, AMC_OVERVIEW_URL
from src.guardrails import (
    PERFORMANCE_REFUSAL,
    format_source_date,
    precheck,
    render_refusal,
)

PERFORMANCE_QUERIES = [
    "What are the returns of HDFC Flexi Cap?",
    "What is the CAGR of HDFC Mid Cap?",
    "What is the XIRR of this fund?",
    "Compare HDFC Large Cap vs HDFC Mid Cap.",
    "Which fund beat the benchmark?",
    "Has HDFC ELSS outperformed its benchmark?",
    "What was the 3-year annualized return?",
    "How much would ₹10,000 have grown in HDFC Flexi Cap?",
    "Show me the performance of HDFC Large Cap.",
]


@pytest.mark.parametrize("query", PERFORMANCE_QUERIES)
def test_performance_is_refused_with_the_prd_template(query):
    decision = precheck(query)
    assert decision.action == "refuse"
    assert decision.rule == "performance"
    assert decision.message == PERFORMANCE_REFUSAL
    assert decision.link in ALLOWED_URLS


def test_resolved_scheme_gets_its_own_page_as_the_educational_link():
    decision = precheck("What are the returns of HDFC Flexi Cap?")
    assert decision.link == (
        "https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth"
    )


def test_generic_performance_question_falls_back_to_the_amc_overview():
    assert precheck("Compare mutual fund returns").link == AMC_OVERVIEW_URL


def test_performance_refusal_renders_link_and_footer():
    final = render_refusal(
        precheck("What are the returns of HDFC Flexi Cap?"), "2026-12-13"
    )
    assert PERFORMANCE_REFUSAL in final
    assert final.endswith(
        f"Last updated from sources: {format_source_date('2026-12-13')}"
    )
    assert sum(final.count(url) for url in ALLOWED_URLS) == 1


@pytest.mark.parametrize(
    "query",
    [
        "What is the expense ratio of HDFC Large Cap?",
        "What is the exit load for HDFC Mid Cap?",
        "What is the benchmark of HDFC ELSS?",
        "What is the NAV of HDFC Flexi Cap?",
        "What is the AUM of HDFC Mid Cap?",
        "What is the riskometer of HDFC Large Cap?",
        "When was HDFC Mid Cap launched?",
        "Who is the fund manager of HDFC ELSS?",
        "What is the minimum SIP for HDFC Large Cap?",
        "How do I download my capital gains statement?",
    ],
)
def test_fact_questions_are_not_refused_as_performance(query):
    assert precheck(query).action == "pass"
