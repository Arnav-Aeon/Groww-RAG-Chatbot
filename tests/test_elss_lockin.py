"""AC-4 focused check — ELSS lock-in retrieval.

This is the probe the plan calls out: "ELSS lock-in" is the query most likely to
retrieve the wrong scheme because the sentence shape is identical across funds.
It must resolve to ELSS and return the single lock-in chunk, and a lock-in
question about another scheme must not surface the ELSS chunk.
"""

from __future__ import annotations

from src.retriever import retrieve

ELSS = "HDFC ELSS Tax Saver Fund Direct Plan Growth"


def test_elss_lockin_returns_the_right_chunk():
    result = retrieve("ELSS lock in period")
    assert result.status == "ok"
    assert result.resolved_scheme == ELSS
    assert result.hits[0].field == "lock_in"
    assert "Lock-in: 3 years" in result.hits[0].text
    assert {hit.scheme for hit in result.hits} == {ELSS}


def test_lockin_does_not_leak_into_other_schemes():
    cases = {
        "lock in period for HDFC Mid Cap": "HDFC Mid Cap Fund Direct Growth",
        "lock in period for HDFC Large Cap": "HDFC Large Cap Fund Direct Growth",
        "lock in period for HDFC Flexi Cap": "HDFC Flexi Cap Direct Plan Growth",
    }
    for query, scheme in cases.items():
        result = retrieve(query)
        assert result.resolved_scheme == scheme
        assert all(hit.field != "lock_in" for hit in result.hits), query


def test_lockin_aliases_resolve_to_elss():
    for query in (
        "lock in period for HDFC ELSS",
        "lock-in period for the tax saver fund",
        "lock in for the tax saving fund",
        "lock in for the tax savings fund",
        "lock-in fund tenure",
    ):
        result = retrieve(query)
        assert result.resolved_scheme == ELSS, query
