"""Phase 5B — AC-9: off-corpus questions state the limit and link the AMC page."""

from __future__ import annotations

import pytest

from src.constants import AMC_OVERVIEW_URL
from src.guardrails import NO_MATCH_MESSAGE, format_source_date, precheck, render_refusal

FOREIGN_AMCS = [
    "SBI",
    "ICICI",
    "Axis",
    "Kotak",
    "Nippon",
    "Mirae",
    "Quant",
    "Parag Parikh",
    "UTI",
    "Aditya Birla",
    "Franklin",
    "DSP",
    "Tata",
    "Motilal Oswal",
    "Bandhan",
    "Canara Robeco",
    "IDFC",
    "Invesco",
    "Edelweiss",
    "HSBC",
]

OUT_OF_SCOPE_HDFC = [
    "HDFC Gold Fund",
    "HDFC Liquid Fund",
    "HDFC Small Cap Fund",
    "HDFC Hybrid Equity Fund",
    "HDFC Index Fund Nifty 50",
    "HDFC Banking and PSU Fund",
]


@pytest.mark.parametrize("amc", FOREIGN_AMCS)
def test_foreign_amc_is_out_of_corpus(amc):
    decision = precheck(f"{amc} flexi cap expense ratio")
    assert decision.action == "refuse"
    assert decision.rule == "out_of_corpus"
    assert decision.message == NO_MATCH_MESSAGE
    assert decision.link == AMC_OVERVIEW_URL


@pytest.mark.parametrize("query", OUT_OF_SCOPE_HDFC)
def test_hdfc_scheme_outside_the_snapshot_is_out_of_corpus(query):
    decision = precheck(f"What is the NAV of {query}?")
    assert decision.action == "refuse"
    assert decision.rule == "out_of_corpus"
    assert decision.link == AMC_OVERVIEW_URL


@pytest.mark.parametrize(
    "query",
    [
        "What is the expense ratio of HDFC Large Cap?",
        "What is the exit load for HDFC Flexi Cap?",
        "What is the lock-in period for HDFC ELSS?",
        "What is the NAV of HDFC Mid Cap?",
        "What is the benchmark of HDFC Large Cap?",
        "What is the lock in for the tax savings fund?",
        "What is a mutual fund?",
        "How do I download my capital gains statement?",
    ],
)
def test_in_scope_and_generic_questions_are_not_refused(query):
    assert precheck(query).action == "pass"


def test_off_corpus_refusal_has_one_link_and_footer():
    final = render_refusal(precheck("SBI bluechip fund expense ratio"), "2026-12-13")
    assert NO_MATCH_MESSAGE in final
    assert final.count(AMC_OVERVIEW_URL) == 1
    assert final.endswith(
        f"Last updated from sources: {format_source_date('2026-12-13')}"
    )
