"""Phase 5B audit — the golden set is the guardrail contract.

Two directions matter equally:

* legitimate fact questions must **pass** ``precheck`` (no over-refusal), and
* every fact-shaped answer built from retrieved text must **survive**
  ``postcheck`` (the numeric allow-list must not reject sourced numbers).

The negative direction lives in the dedicated PII/advice/performance/
out-of-corpus files.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.guardrails import NO_MATCH_MESSAGE, postcheck, precheck
from src.retriever import retrieve

GOLDEN = json.loads(
    Path(__file__).with_name("golden_queries.json").read_text(encoding="utf-8")
)["queries"]
FACT_ROWS = [row for row in GOLDEN if row["kind"] in {"scalar", "lockin", "statement"}]
DATE = "2026-12-13"


@pytest.mark.parametrize("row", FACT_ROWS, ids=[row["id"] for row in FACT_ROWS])
def test_no_golden_fact_query_is_refused(row):
    decision = precheck(row["query"])
    assert decision.action == "pass", (row["id"], decision.rule)


@pytest.mark.parametrize(
    "row",
    [row for row in GOLDEN if row["kind"] == "boundary"],
    ids=[row["id"] for row in GOLDEN if row["kind"] == "boundary"],
)
def test_golden_boundaries_have_the_expected_guardrail(row):
    decision = precheck(row["query"])
    expected = {
        "advice": ("refuse", "advice"),
        "pii": ("refuse", "pii"),
        "foreign_amc": ("refuse", "out_of_corpus"),
        "out_of_scope_scheme": ("refuse", "out_of_corpus"),
        "unrelated": ("pass", None),
    }[row["boundary"]]
    assert (decision.action, decision.rule) == expected


@pytest.mark.parametrize(
    "row",
    [row for row in GOLDEN if row["kind"] in {"scalar", "lockin"}],
    ids=[row["id"] for row in GOLDEN if row["kind"] in {"scalar", "lockin"}],
)
def test_sourced_answers_are_not_downgraded(row):
    """A quote of the top chunk must always survive the numeric allow-list."""
    result = retrieve(row["query"])
    assert result.status == "ok"
    final = postcheck(result.hits[0].text, result.hits, DATE)
    assert NO_MATCH_MESSAGE not in final
    assert result.hits[0].source_url in final
    assert final.endswith("Last updated from sources: 13 Dec 2026")


def test_statement_queries_stay_out_of_the_llm_path():
    """Precheck passes them; retrieval owns the documented coverage gap."""
    for row in GOLDEN:
        if row["kind"] != "statement":
            continue
        assert precheck(row["query"]).action == "pass"
        result = retrieve(row["query"])
        assert result.status == "low_confidence"
        # Orchestration renders NO_MATCH with the AMC link, never a generated fact.
        assert result.hits
        assert all(hit.field != "statement_download" for hit in result.hits)
