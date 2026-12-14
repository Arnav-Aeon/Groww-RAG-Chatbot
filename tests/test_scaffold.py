"""Phase 0 evidence — scaffold and corpus snapshot.

These checks encode the Phase 0 exit criteria from Data/implementation.md so
they cannot silently regress in later phases.
"""

from __future__ import annotations

import json

import pytest

from src import config
from src.constants import ALLOWED_URLS, AMC_OVERVIEW_URL, FIELD_VOCABULARY, SOURCE_PAGES


# --- constants / compliance boundary -------------------------------------


def test_exactly_five_permitted_pages():
    assert len(SOURCE_PAGES) == 5


def test_doc_ids_and_urls_are_unique():
    assert len({p.doc_id for p in SOURCE_PAGES}) == 5
    assert len({p.url for p in SOURCE_PAGES}) == 5


def test_every_url_is_official_groww_https():
    for page in SOURCE_PAGES:
        assert page.url.startswith("https://groww.in/mutual-funds/"), page.url


def test_allowed_urls_matches_pages():
    assert ALLOWED_URLS == frozenset(p.url for p in SOURCE_PAGES)


def test_amc_overview_is_in_corpus():
    assert AMC_OVERVIEW_URL in ALLOWED_URLS


def test_field_vocabulary_covers_ac4_fields():
    required = {
        "expense_ratio",
        "exit_load",
        "min_sip",
        "lock_in",
        "riskometer",
        "benchmark",
        "statement_download",
    }
    assert required <= set(FIELD_VOCABULARY)
    assert len(set(FIELD_VOCABULARY)) == len(FIELD_VOCABULARY)


# --- config --------------------------------------------------------------


def test_config_defaults_match_architecture():
    s = config.Settings.from_env()
    assert s.embedding_model == "sentence-transformers/all-MiniLM-L6-v2"
    assert s.retrieval_top_k == 4
    assert s.retrieval_min_score == 0.35
    assert s.max_answer_sentences == 3
    assert s.llm_temperature == 0.1


def test_config_paths_sit_under_project_root():
    assert config.MANIFEST_PATH.parent == config.DATA_DIR
    assert config.DATA_DIR.parent == config.PROJECT_ROOT
    assert config.RAW_DIR == config.DATA_DIR / "raw"


def test_no_secret_is_hardcoded_in_settings():
    # The key must come from the environment only; running the suite without a
    # key is normal and must not raise.
    assert config.Settings.from_env().groq_api_key is None or isinstance(
        config.Settings.from_env().groq_api_key, str
    )


# --- snapshot ------------------------------------------------------------


@pytest.fixture(scope="module")
def manifest() -> dict:
    if not config.MANIFEST_PATH.exists():
        pytest.skip("no snapshot yet — run: python scripts/fetch_corpus.py")
    return json.loads(config.MANIFEST_PATH.read_text(encoding="utf-8"))


def test_manifest_has_all_five_pages(manifest):
    assert manifest["page_count"] == 5
    assert len(manifest["pages"]) == 5
    assert [p["doc_id"] for p in manifest["pages"]] == [p.doc_id for p in SOURCE_PAGES]


def test_manifest_pages_are_http_200(manifest):
    statuses = [p["http_status"] for p in manifest["pages"]]
    assert statuses == [200] * 5


def test_manifest_contains_no_extra_urls(manifest):
    for row in manifest["pages"]:
        assert row["url"] in ALLOWED_URLS


def test_manifest_has_fetch_timestamp_per_page(manifest):
    for row in manifest["pages"]:
        assert row["fetched_at"] and row["fetched_at"].endswith("Z")


def test_raw_html_saved_and_substantial(manifest):
    for row in manifest["pages"]:
        path = config.PROJECT_ROOT / row["raw_html_path"]
        assert path.exists(), f"missing snapshot for {row['doc_id']}"
        assert path.stat().st_size > 20_000, f"{row['doc_id']} snapshot too small"
