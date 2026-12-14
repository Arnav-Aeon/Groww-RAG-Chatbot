"""Phase 1 evidence — loading stage (PRD AC-1).

Encodes the Phase 1 exit criteria so a later parser change cannot silently
degrade the corpus into something emptier, noisier, or out of scope.
"""

from __future__ import annotations

import json

import pytest

from src import config
from src.constants import ALLOWED_URLS, SOURCE_PAGES
from src.loader import LoaderError, _is_usable, load_all, load_document

SCHEME_DOC_IDS = [p.doc_id for p in SOURCE_PAGES if p.doc_id != "hdfc_amc_overview"]


@pytest.fixture(scope="module")
def manifest() -> dict:
    return load_all(refresh=False)


def _text(doc_id: str) -> str:
    return (config.RAW_DIR / f"{doc_id}.txt").read_text(encoding="utf-8")


# --- manifest contract ----------------------------------------------------


def test_five_pages_loaded(manifest):
    assert manifest["page_count"] == 5
    assert [r["doc_id"] for r in manifest["pages"]] == [p.doc_id for p in SOURCE_PAGES]


def test_every_page_has_a_text_artefact(manifest):
    for row in manifest["pages"]:
        assert row["raw_path"], f"{row['doc_id']} has no raw_path"
        assert (config.PROJECT_ROOT / row["raw_path"]).exists()
        assert row["content_chars"] == len(_text(row["doc_id"]))


def test_exactly_five_urls_and_all_permitted(manifest):
    urls = [row["url"] for row in manifest["pages"]]
    assert len(urls) == 5
    assert len(set(urls)) == 5
    assert set(urls) <= ALLOWED_URLS


def test_extractor_is_recorded_for_diagnosability(manifest):
    for row in manifest["pages"]:
        assert row["extractor"] in {"next_data", "readability", "body"}


def test_structured_extractor_succeeded_on_first_choice(manifest):
    """A fallback extractor means the JSON contract moved — surface it as a failure."""
    assert all(row["extractor"] == "next_data" for row in manifest["pages"])


# --- text content ---------------------------------------------------------


@pytest.mark.parametrize("doc_id", SCHEME_DOC_IDS)
def test_scheme_text_has_required_labels(doc_id):
    text = _text(doc_id)
    assert "Expense ratio" in text
    assert "Exit load" in text


@pytest.mark.parametrize("doc_id", SCHEME_DOC_IDS)
def test_scheme_name_matches_constants(doc_id):
    page = next(p for p in SOURCE_PAGES if p.doc_id == doc_id)
    assert f"Scheme: {page.scheme}" in _text(doc_id)


@pytest.mark.parametrize(
    "doc_id,expected",
    [
        ("hdfc_large_cap", ["Expense ratio: 1.0%", "Base expense ratio: 0.81%", "Benchmark: NIFTY 100 TRI"]),
        ("hdfc_flexi_cap", ["Expense ratio: 0.74%", "Base expense ratio: 0.56%", "Benchmark: NIFTY 500 TRI"]),
        ("hdfc_elss", ["Expense ratio: 1.18%", "Exit load: Nil", "Lock-in: 3 years", "Min. SIP: ₹500"]),
        ("hdfc_mid_cap", ["Expense ratio: 0.73%", "Benchmark: NIFTY Midcap 150 TRI"]),
    ],
)
def test_values_preserved_verbatim(doc_id, expected):
    text = _text(doc_id)
    for fragment in expected:
        assert fragment in text, f"{doc_id} missing {fragment!r}"


@pytest.mark.parametrize("doc_id", SCHEME_DOC_IDS)
def test_minimum_sip_and_minimum_investment_both_present(doc_id):
    text = _text(doc_id)
    assert "Min. SIP: ₹" in text
    assert "Min. for 1st investment: ₹" in text


def test_lock_in_exists_only_for_elss():
    assert "Lock-in:" in _text("hdfc_elss")
    for doc_id in ("hdfc_large_cap", "hdfc_flexi_cap", "hdfc_mid_cap"):
        assert "Lock-in:" not in _text(doc_id)


def test_amc_page_is_short_and_amc_level():
    text = _text("hdfc_amc_overview")
    assert "AMC name: HDFC Mutual Fund" in text
    assert "AMC total AUM" in text
    # The scheme cards must not have leaked in (field_inventory §5.4).
    assert "Expense ratio:" not in text


@pytest.mark.parametrize("doc_id", [p.doc_id for p in SOURCE_PAGES])
def test_no_performance_or_crosssell_content(doc_id):
    """PRD §9 forbids performance claims; chrome must not leak into the corpus."""
    lowered = _text(doc_id).lower()
    for marker in (
        "cagr",
        "xirr",
        "annualised return",
        "sip calculator",
        "similar funds",
        "top rated funds",
        "return1y",
    ):
        assert marker not in lowered, f"{doc_id} contains {marker!r}"


# --- public API -----------------------------------------------------------


def test_load_document_returns_document_contract():
    doc = load_document("hdfc_flexi_cap")
    assert doc.doc_id == "hdfc_flexi_cap"
    assert doc.scheme == "HDFC Flexi Cap Direct Plan Growth"
    assert doc.amc == "HDFC Mutual Fund"
    assert doc.url in ALLOWED_URLS
    assert doc.text.startswith("Source URL:")
    assert doc.http_status == 200
    assert doc.fetched_at.endswith("Z")
    assert doc.extractor == "next_data"


def test_load_document_rejects_unknown_id():
    with pytest.raises(LoaderError, match="unknown doc_id"):
        load_document("hdfc_nonexistent")


def test_offline_load_does_not_touch_the_network(monkeypatch):
    def boom(*args, **kwargs):  # pragma: no cover - only runs on regression
        raise AssertionError("load_all(refresh=False) must not perform network I/O")

    monkeypatch.setattr("src.loader.httpx.Client", boom)
    manifest = load_all(refresh=False)
    assert manifest["page_count"] == 5


# --- fallback guard -------------------------------------------------------


def test_contaminated_fallback_text_is_rejected():
    page = next(p for p in SOURCE_PAGES if p.doc_id == "hdfc_flexi_cap")
    noisy = (
        "Expense ratio: 0.74%\nExit load: 1%\n"
        + ("Similar funds and SIP calculator widgets. " * 200)
    )
    assert _is_usable(page, noisy, "body") is False


def test_structured_text_accepted_at_compact_length():
    page = next(p for p in SOURCE_PAGES if p.doc_id == "hdfc_elss")
    assert _is_usable(page, _text("hdfc_elss"), "next_data") is True


def test_manifest_is_valid_json_on_disk():
    data = json.loads(config.MANIFEST_PATH.read_text(encoding="utf-8"))
    assert set(data) >= {"corpus_version", "fetched_at", "pages"}
    assert all({"doc_id", "url", "raw_path", "extractor"} <= set(r) for r in data["pages"])
