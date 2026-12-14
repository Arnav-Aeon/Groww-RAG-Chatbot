"""AC-4 partial — the statement-download coverage gap.

The Phase 0 gate left this scope question undecided. The working state is: no
``statement_download`` chunks exist, so the query must return low confidence and
let orchestration render the coverage/no-match template with the AMC overview
link. These tests make that state explicit; if the decision changes, they fail
on purpose and point at the place to update.
"""

from __future__ import annotations

import json

from src import config
from src.embedder import get_collection
from src.retriever import retrieve

QUERIES = (
    "How do I download my capital gains statement?",
    "Where can I get my mutual fund account statement?",
)


def _chunks() -> list[dict]:
    return [
        json.loads(line)
        for line in config.CHUNKS_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_corpus_has_no_statement_chunks_while_scope_is_undecided():
    assert not [chunk for chunk in _chunks() if chunk["field"] == "statement_download"]
    collection = get_collection()
    assert collection.get(where={"field": "statement_download"}, include=[])["ids"] == []


def test_statement_queries_are_low_confidence():
    for query in QUERIES:
        result = retrieve(query)
        assert result.status == "low_confidence", query
        assert result.trace["statement_gap"] is True
        assert any("statement" in note for note in result.notes), query


def test_statement_queries_never_return_an_invented_statement_chunk():
    for query in QUERIES:
        result = retrieve(query)
        assert not [hit for hit in result.hits if hit.field == "statement_download"]
