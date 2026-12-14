"""Phase 2 evidence — chunking stage (PRD AC-2).

Covers the measurable checks listed in implementation.md Phase 2 and the
metadata contract the vector store relies on in Phase 3.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from src import chunker, config
from src.chunker import (
    Chunk,
    ChunkerError,
    count_tokens,
    label_to_field,
    parse_document_text,
    split_to_limit,
)
from src.constants import ALLOWED_URLS, FIELD_VOCABULARY, SOURCE_PAGES
from src.loader import Document

SCHEME_DOC_IDS = [p.doc_id for p in SOURCE_PAGES if p.doc_id != "hdfc_amc_overview"]
CHUNK_ID_RE = re.compile(r"^[a-z0-9_]+::[a-z_]+::\d+$")
REQUIRED_FIELDS = ["expense_ratio", "exit_load", "min_sip", "riskometer", "benchmark", "description"]


@pytest.fixture(scope="module")
def rows() -> list[dict]:
    path = config.CHUNKS_PATH
    assert path.exists(), "run: python -m src.chunker"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def texts(rows: list[dict], doc_id: str, field: str | None = None) -> list[str]:
    return [
        r["text"]
        for r in rows
        if r["doc_id"] == doc_id and (field is None or r["field"] == field)
    ]


# --- artefact and volume --------------------------------------------------


def test_chunks_file_is_one_json_object_per_line(rows):
    assert rows
    for row in rows:
        assert isinstance(row, dict)


def test_chunk_volume_is_sane(rows):
    # implementation.md Phase 2: 30–100 chunks for a 5-page corpus.
    assert 30 <= len(rows) <= 100


def test_every_page_contributes_chunks(rows):
    by_doc: dict[str, int] = {}
    for row in rows:
        by_doc[row["doc_id"]] = by_doc.get(row["doc_id"], 0) + 1
    for doc_id in SCHEME_DOC_IDS:
        assert by_doc[doc_id] >= 3, f"{doc_id} produced {by_doc.get(doc_id, 0)} chunks"
    assert by_doc["hdfc_amc_overview"] == 1


# --- metadata contract (AC-2) --------------------------------------------


def test_required_metadata_is_present_and_non_null(rows):
    keys = {
        "chunk_id",
        "doc_id",
        "amc",
        "scheme",
        "category",
        "field",
        "text",
        "source_url",
        "fetched_at",
        "tokens",
        "chunker_version",
    }
    for row in rows:
        assert keys <= set(row), f"missing keys in {row.get('chunk_id')}"
        for key in keys:
            assert row[key] not in (None, ""), f"{row['chunk_id']} has empty {key}"


def test_chunk_ids_are_unique_and_well_formed(rows):
    ids = [row["chunk_id"] for row in rows]
    assert len(ids) == len(set(ids))
    for chunk_id in ids:
        assert CHUNK_ID_RE.match(chunk_id), chunk_id
        assert chunk_id.split("::")[0] == next(
            row["doc_id"] for row in rows if row["chunk_id"] == chunk_id
        )


def test_fields_use_the_closed_vocabulary(rows):
    for row in rows:
        assert row["field"] in FIELD_VOCABULARY, row["field"]


def test_source_urls_are_permitted(rows):
    for row in rows:
        assert row["source_url"] in ALLOWED_URLS


def test_fetched_at_is_the_snapshot_date(rows):
    manifest = json.loads(config.MANIFEST_PATH.read_text(encoding="utf-8"))
    for row in rows:
        assert row["fetched_at"] == manifest["fetched_at"]


def test_chunker_version_recorded(rows):
    assert {row["chunker_version"] for row in rows} == {"v1"}


# --- text contract --------------------------------------------------------


def test_text_follows_the_scheme_prefix_template(rows):
    for row in rows:
        assert row["text"].startswith(f"{row['scheme']} — "), row["chunk_id"]


def test_no_chunk_exceeds_the_token_cap(rows):
    for row in rows:
        assert row["tokens"] <= chunker.MAX_TOKENS, row["chunk_id"]
        assert row["tokens"] == count_tokens(row["text"]), row["chunk_id"]


def test_every_fact_chunk_traces_back_to_loaded_text(rows):
    """Each chunk body must exist verbatim in the Phase 1 fact sheet."""
    raw = {
        doc_id: (config.RAW_DIR / f"{doc_id}.txt").read_text(encoding="utf-8")
        for doc_id in {row["doc_id"] for row in rows}
    }
    for row in rows:
        if row["field"] in {"description", "amc_overview"}:
            continue  # description is re-flowed; AMC chunk joins several lines
        body = row["text"].split(" — ", 1)[1]
        assert body in raw[row["doc_id"]], f"{row['chunk_id']} not traceable to source"


def test_expense_ratio_chunks_contain_a_percentage(rows):
    expense = [r for r in rows if r["field"] == "expense_ratio"]
    assert expense
    for row in expense:
        assert "%" in row["text"]


def test_lock_in_exists_only_for_elss(rows):
    lock = [r for r in rows if r["field"] == "lock_in"]
    assert len(lock) == 1
    assert lock[0]["doc_id"] == "hdfc_elss"
    assert "3 years" in lock[0]["text"]


@pytest.mark.parametrize("doc_id", SCHEME_DOC_IDS)
def test_each_scheme_has_the_ac4_fields(rows, doc_id):
    fields = {r["field"] for r in rows if r["doc_id"] == doc_id}
    missing = [f for f in REQUIRED_FIELDS if f not in fields]
    assert not missing, f"{doc_id} missing {missing}"


@pytest.mark.parametrize(
    "doc_id,field,expected",
    [
        ("hdfc_elss", "expense_ratio", "HDFC ELSS Tax Saver Fund Direct Plan Growth — Expense ratio: 1.18%"),
        ("hdfc_elss", "lock_in", "HDFC ELSS Tax Saver Fund Direct Plan Growth — Lock-in: 3 years"),
        ("hdfc_elss", "exit_load", "HDFC ELSS Tax Saver Fund Direct Plan Growth — Exit load: Nil"),
        ("hdfc_flexi_cap", "expense_ratio", "HDFC Flexi Cap Direct Plan Growth — Expense ratio: 0.74%"),
        ("hdfc_mid_cap", "benchmark", "HDFC Mid Cap Fund Direct Growth — Benchmark: NIFTY Midcap 150 TRI"),
        ("hdfc_large_cap", "riskometer", "HDFC Large Cap Fund Direct Growth — Riskometer: Moderately High"),
    ],
)
def test_values_survive_chunking_verbatim(rows, doc_id, field, expected):
    assert expected in texts(rows, doc_id, field)


def test_both_expense_ratios_are_kept_distinct(rows):
    got = texts(rows, "hdfc_flexi_cap", "expense_ratio")
    assert len(got) == 2
    assert any("Base expense ratio: 0.56%" in t for t in got)
    assert any(t.endswith("Expense ratio: 0.74%") for t in got)


def test_both_minimums_are_kept_distinct(rows):
    sip = texts(rows, "hdfc_elss", "min_sip")
    investment = texts(rows, "hdfc_elss", "min_investment")
    assert sip and "Min. SIP: ₹500" in sip[0]
    assert investment and "Min. for 1st investment: ₹500" in investment[0]


def test_missing_fields_are_omitted_not_faked(rows):
    haystack = " ".join(r["text"] for r in rows).lower()
    for filler in ("not applicable", "n/a", "none available", "unknown"):
        assert filler not in haystack


def test_no_performance_content_in_any_chunk(rows):
    haystack = " ".join(r["text"] for r in rows).lower()
    for marker in ("cagr", "xirr", "annualised return", "returns higher than", "alpha"):
        assert marker not in haystack


def test_no_statement_chunks_while_scope_is_undecided(rows):
    """field_inventory §4: statement coverage is undecided, so nothing may claim it."""
    assert not [r for r in rows if r["field"] == "statement_download"]


def test_amc_page_cards_are_not_in_the_corpus(rows):
    amc = [r for r in rows if r["doc_id"] == "hdfc_amc_overview"]
    assert len(amc) == 1
    assert amc[0]["field"] == "amc_overview"
    assert "HDFC Pharma" not in amc[0]["text"]


# --- parsing helpers ------------------------------------------------------


def test_parse_splits_header_facts_and_description():
    text = (
        "Source URL: https://example\n"
        "Scheme: Demo Fund\n"
        "\n"
        "Expense ratio: 1.0%\n"
        "Min. SIP: ₹100\n"
        "\n"
        "About the fund:\n"
        "First sentence. Second sentence. Third sentence.\n"
    )
    header, facts, description = parse_document_text(text)
    assert header["scheme"] == "Demo Fund"
    assert facts == [("Expense ratio", "1.0%"), ("Min. SIP", "₹100")]
    assert description == "First sentence. Second sentence. Third sentence."


def test_label_to_field_handles_aliases_and_unknowns():
    assert label_to_field("Expense ratio") == "expense_ratio"
    assert label_to_field("Base expense ratio") == "expense_ratio"
    assert label_to_field("Minimum SIP") == "min_sip"
    assert label_to_field("Lock-in") == "lock_in"
    assert label_to_field("Benchmark index name") == "benchmark"
    assert label_to_field("Something else") == "other"


def test_split_respects_limit_and_keeps_numbers_with_units():
    long_text = " ".join(f"Fact {i} is ₹{i}00 and 0.{i}%." for i in range(1, 40))
    parts = split_to_limit(long_text, limit=40)
    assert len(parts) > 1
    assert all(count_tokens(p) <= 40 for p in parts)
    rejoined = " ".join(parts)
    assert rejoined == long_text  # no content lost
    for part in parts:
        assert not part.endswith("₹")
        assert not part.endswith("0.")


# --- guards and determinism ----------------------------------------------


def test_short_page_aborts_the_build(monkeypatch, tmp_path):
    doc = Document(
        doc_id="hdfc_elss",
        scheme="HDFC ELSS Tax Saver Fund Direct Plan Growth",
        amc="HDFC Mutual Fund",
        url="https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth",
        text="Source URL: x\nScheme: HDFC ELSS Tax Saver Fund Direct Plan Growth\n\nExpense ratio: 1.18%\n",
        fetched_at="2026-12-13T19:30:45Z",
        http_status=200,
        extractor="next_data",
        raw_path="Data/raw/hdfc_elss.txt",
    )
    monkeypatch.setattr(chunker, "iter_documents", lambda: iter([doc]))
    monkeypatch.setattr(
        "src.loader.load_all",
        lambda refresh=False: {
            "fetched_at": "2026-12-13",
            "pages": [
                {
                    "doc_id": "hdfc_elss",
                    "scheme": doc.scheme,
                    "category": "ELSS",
                    "fetched_at": doc.fetched_at,
                    "url": doc.url,
                }
            ],
        },
    )
    with pytest.raises(ChunkerError, match="only 1 chunk"):
        chunker.chunk_all(tmp_path / "chunks.jsonl")


def test_output_is_deterministic(tmp_path):
    first = tmp_path / "a.jsonl"
    second = tmp_path / "b.jsonl"
    chunker.chunk_all(first)
    chunker.chunk_all(second)
    assert first.read_bytes() == second.read_bytes()


def test_rebuild_matches_committed_artefact(tmp_path):
    fresh = tmp_path / "fresh.jsonl"
    chunker.chunk_all(fresh)
    assert fresh.read_bytes() == config.CHUNKS_PATH.read_bytes()
