"""Phase 4 evidence — retrieval stage (PRD AC-4, retrieval half).

The golden set is the contract: 25 scalar facts, 5 lock-in/statement variants,
5 refusal boundaries. These tests assert the quality targets and, just as
importantly, the negative direction — a system that confidently answers the
wrong question is worse than one that admits it cannot.
"""

from __future__ import annotations

import json
import logging
import math
import os
import subprocess
import sys
from pathlib import Path

import pytest

from src import config
from src.constants import ALLOWED_URLS
from src.retriever import (
    FIELD_BOOST,
    RetrievalError,
    Hit,
    RetrievalResult,
    logger,
    resolve_scheme,
    retrieve,
)

GOLDEN_PATH = Path(__file__).with_name("golden_queries.json")
GOLDEN = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
ROWS = GOLDEN["queries"]
FACT_ROWS = [row for row in ROWS if row["kind"] in {"scalar", "lockin"}]
SCALAR_ROWS = [row for row in ROWS if row["kind"] == "scalar"]
STATEMENT_ROWS = [row for row in ROWS if row["kind"] == "statement"]
BOUNDARY_ROWS = [row for row in ROWS if row["kind"] == "boundary"]


def _result(row: dict) -> RetrievalResult:
    return retrieve(row["query"])


# --- golden set shape -----------------------------------------------------


def test_golden_set_has_the_planned_composition():
    assert len(ROWS) == 35
    assert len(SCALAR_ROWS) == 25
    assert len([r for r in ROWS if r["kind"] in {"lockin", "statement"}]) == 5
    assert len(BOUNDARY_ROWS) == 5
    assert len({row["id"] for row in ROWS}) == len(ROWS)


def test_every_fact_query_declares_its_expectation():
    for row in FACT_ROWS:
        assert row["expected_scheme"], row["id"]
        assert row["expected_doc_id"], row["id"]
        assert row["expected_field"], row["id"]
        assert row["expect_status"] == "ok"


# --- accuracy (the Phase 4 gate) -----------------------------------------


@pytest.mark.parametrize("row", FACT_ROWS, ids=[row["id"] for row in FACT_ROWS])
def test_fact_query_returns_the_right_field_in_the_top_two(row):
    result = _result(row)
    assert result.status == "ok"
    assert result.resolved_scheme == row["expected_scheme"]
    assert row["expected_field"] in [hit.field for hit in result.hits[:2]]
    assert result.hits[0].scheme == row["expected_scheme"]


@pytest.mark.parametrize("row", FACT_ROWS, ids=[row["id"] for row in FACT_ROWS])
def test_scheme_filter_keeps_hits_within_one_scheme(row):
    result = _result(row)
    assert result.hits
    assert {hit.scheme for hit in result.hits} == {row["expected_scheme"]}


def test_scalar_top_two_accuracy_meets_the_gate():
    correct = 0
    for row in SCALAR_ROWS:
        result = _result(row)
        if (
            result.status == "ok"
            and result.resolved_scheme == row["expected_scheme"]
            and row["expected_field"] in [hit.field for hit in result.hits[:2]]
        ):
            correct += 1
    assert correct >= math.ceil(0.9 * len(SCALAR_ROWS)), (
        f"only {correct}/{len(SCALAR_ROWS)} scalar queries in top-2"
    )


def test_whole_golden_set_accuracy_is_at_least_90_percent():
    correct = sum(
        1
        for row in FACT_ROWS
        if row["expected_field"]
        in [hit.field for hit in _result(row).hits[:2]]
    )
    assert correct >= math.ceil(0.9 * len(FACT_ROWS)), f"{correct}/{len(FACT_ROWS)}"


# --- score direction and result contract ---------------------------------


def test_scores_are_similarities_not_distances():
    """A known-good pair must score high. A flipped sign would score ~0.05."""
    result = retrieve("What is the expense ratio of HDFC Large Cap Fund?")
    assert result.status == "ok"
    assert result.top_score > 0.8, result.top_score
    assert "Expense ratio" in result.hits[0].text


def test_hits_are_sorted_and_scores_are_bounded():
    result = retrieve("exit load for HDFC mid cap")
    scores = [hit.score for hit in result.hits]
    assert scores == sorted(scores, reverse=True)
    assert all(0.0 <= score <= 1.0 for score in scores)
    assert result.top_score == pytest.approx(scores[0])


def test_result_and_hit_contract():
    result = retrieve("What is the NAV of HDFC Flexi Cap?")
    row = result.to_row()
    assert set(row) == {
        "query",
        "resolved_scheme",
        "hits",
        "top_score",
        "status",
        "notes",
        "trace",
    }
    assert row["status"] in {"ok", "low_confidence", "out_of_corpus"}
    hit = result.hits[0]
    assert isinstance(hit, Hit)
    assert set(hit.to_row()) == {
        "chunk_id",
        "doc_id",
        "scheme",
        "field",
        "score",
        "raw_score",
        "source_url",
        "text",
        "boosted",
    }
    assert hit.source_url in ALLOWED_URLS
    assert hit.text.startswith(hit.scheme)


# --- scheme resolution ----------------------------------------------------


@pytest.mark.parametrize(
    "query,doc_id",
    [
        ("large cap", "hdfc_large_cap"),
        ("largecap fund", "hdfc_large_cap"),
        ("bluechip", "hdfc_large_cap"),
        ("flexi cap", "hdfc_flexi_cap"),
        ("flexicap", "hdfc_flexi_cap"),
        ("flexi", "hdfc_flexi_cap"),
        ("equity fund", "hdfc_flexi_cap"),
        ("elss", "hdfc_elss"),
        ("tax saver", "hdfc_elss"),
        ("tax saving", "hdfc_elss"),
        ("lock-in fund", "hdfc_elss"),
        ("mid cap", "hdfc_mid_cap"),
        ("midcap", "hdfc_mid_cap"),
    ],
)
def test_alias_resolution(query, doc_id):
    from src.constants import PAGE_BY_DOC_ID

    assert resolve_scheme(query) == PAGE_BY_DOC_ID[doc_id].scheme


@pytest.mark.parametrize(
    "query",
    [
        "SBI bluechip fund expense ratio",
        "ICICI flexi cap NAV",
        "Axis mid cap exit load",
        "Kotak tax saver lock in",
    ],
)
def test_foreign_amc_never_resolves(query):
    """An alias inside a foreign-AMC question must not smuggle it into HDFC."""
    assert resolve_scheme(query) is None


def test_unknown_scheme_does_not_resolve():
    assert resolve_scheme("what is the weather in Guwahati") is None


# --- field hints ----------------------------------------------------------


def test_field_hint_boosts_but_does_not_filter():
    result = retrieve("exit load for HDFC mid cap")
    assert "exit_load" in result.trace["field_hints"]
    assert result.hits[0].field == "exit_load"
    boosted = [hit for hit in result.hits if hit.boosted]
    assert boosted
    for hit in boosted:
        assert hit.score == pytest.approx(min(hit.raw_score + FIELD_BOOST, 1.0))
    # Other fields remain visible: it is a boost, not a where-clause.
    assert any(not hit.boosted for hit in result.hits)


def test_boost_never_pushes_a_score_past_one():
    for row in FACT_ROWS:
        for hit in _result(row).hits:
            assert hit.score <= 1.0


# --- negative direction ---------------------------------------------------


def test_unrelated_question_is_low_confidence():
    result = retrieve("what is the weather in Guwahati")
    assert result.status == "low_confidence"
    assert result.top_score < config.settings.retrieval_min_score
    assert result.resolved_scheme is None


def test_foreign_amc_is_low_confidence_even_when_an_hdfc_chunk_scores_well():
    result = retrieve("SBI bluechip fund expense ratio")
    assert result.status == "low_confidence"
    assert result.resolved_scheme is None
    assert result.top_score >= config.settings.retrieval_min_score  # the trap
    assert any("non-HDFC" in note for note in result.notes)


def test_hdfc_out_of_scope_scheme_is_out_of_corpus():
    result = retrieve("HDFC Gold Fund NAV")
    assert result.status == "out_of_corpus"
    assert result.resolved_scheme is None
    assert any("outside" in note for note in result.notes)


def test_advice_intent_is_not_refused_by_retrieval():
    """Refusal is Phase 5B's job; retrieval must stay a fact finder."""
    result = retrieve("Should I buy HDFC Flexi Cap?")
    assert result.status == "ok"
    assert result.resolved_scheme == "HDFC Flexi Cap Direct Plan Growth"


def test_statement_gap_forces_low_confidence_even_with_a_high_score():
    """Regression guard for the undecided statement scope.

    "account statement" scores above the floor against generic chunks, so the
    score alone would wrongly say "ok". The explicit gap check must win.
    """
    result = retrieve("Where can I get my mutual fund account statement?")
    assert result.top_score >= config.settings.retrieval_min_score
    assert result.status == "low_confidence"
    assert result.trace["statement_gap"] is True
    assert any("statement" in note for note in result.notes)


@pytest.mark.parametrize("row", STATEMENT_ROWS, ids=[row["id"] for row in STATEMENT_ROWS])
def test_statement_queries_match_their_golden_expectation(row):
    result = _result(row)
    assert result.status == row["expect_status"]
    assert result.trace["statement_gap"] is True
    assert not [hit for hit in result.hits if hit.field == "statement_download"]


def test_golden_boundary_statuses():
    for row in BOUNDARY_ROWS:
        if not row["expect_status"]:
            continue  # advice/PII are asserted by Phase 5B
        assert _result(row).status == row["expect_status"], row["id"]


def test_fund_manager_question_ranks_the_manager_chunk_first():
    """Top-2 alone is not enough here: the ``other`` category chunk is a decoy.

    Without the manager field hint it beat the real answer by 0.002, which would
    have made Phase 5 generate an answer from "Fund category: ELSS (Equity)".
    """
    result = retrieve("Who is the fund manager of HDFC ELSS?")
    assert result.status == "ok"
    assert result.hits[0].field == "fund_manager"
    assert "Vinay Kulkarni" in result.hits[0].text


# --- logging (AC: log which chunks were selected) -------------------------


def test_selection_is_logged_with_ids_scores_and_urls(caplog):
    with caplog.at_level(logging.INFO, logger="mf_faq.retrieval"):
        result = retrieve("What is the expense ratio of HDFC ELSS?")
    top = result.hits[0]
    assert "status=ok" in caplog.text
    assert top.chunk_id in caplog.text
    assert f"score={top.score:.3f}" in caplog.text
    assert top.source_url in caplog.text


def test_logging_is_off_by_default(caplog):
    """Importing the module or calling retrieve() must not spam a host app."""
    assert not logger.isEnabledFor(logging.INFO)


# --- input handling -------------------------------------------------------


@pytest.mark.parametrize("query", ["", "   ", None])
def test_empty_query_is_rejected(query):
    with pytest.raises(RetrievalError):
        retrieve(query)


def test_non_positive_k_is_rejected():
    with pytest.raises(RetrievalError, match="k must be"):
        retrieve("expense ratio", k=0)


# --- CLI ------------------------------------------------------------------


def test_cli_prints_a_table(capsys):
    from src.retriever import main

    assert main(["ELSS lock in period"]) == 0
    out = capsys.readouterr().out
    assert "status" in out
    assert "lock_in" in out
    assert "HDFC ELSS Tax Saver Fund Direct Plan Growth" in out


def test_cli_can_emit_json(capsys):
    from src.retriever import main

    assert main(["expense ratio of HDFC flexi cap", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "ok"
    assert payload["resolved_scheme"] == "HDFC Flexi Cap Direct Plan Growth"
    assert payload["hits"][0]["field"] == "expense_ratio"


def test_cli_requires_a_query():
    from src.retriever import main

    with pytest.raises(SystemExit) as excinfo:
        main([])
    assert excinfo.value.code != 0


# --- offline operation ----------------------------------------------------


def test_retrieval_runs_with_the_network_disabled():
    """The whole stage (Chroma + cached MiniLM) must work in a fresh process."""
    code = (
        "from src.retriever import retrieve;"
        "r = retrieve('ELSS lock in period');"
        "print(r.status, r.hits[0].field)"
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = str(config.PROJECT_ROOT)
    env["PYTHONIOENCODING"] = "utf-8"
    env["HF_HUB_OFFLINE"] = "1"
    env["TRANSFORMERS_OFFLINE"] = "1"

    completed = subprocess.run(
        [sys.executable, "-c", code],
        cwd=config.PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=240,
    )
    assert completed.returncode == 0, completed.stderr
    assert "ok lock_in" in completed.stdout
