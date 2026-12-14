"""Phase 6 — UI contract and orchestration.

The UI is tested two ways:

* the pipeline is exercised headlessly through ``src.orchestrator`` with fake
  retrieval/generation, so no key or network is needed;
* the Streamlit shell is rendered with ``streamlit.testing.v1.AppTest`` on a
  cold start (and for refusal/PII turns that never reach the model).

The 375 px layout is a manual browser check because AppTest has no viewport.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from src.config import settings
from src.constants import ALLOWED_URLS, AMC_OVERVIEW_URL
from src.embedder import EmbedderError
from src.generator import GeneratorError, manifest_fetched_at
from src.guardrails import (
    ADVICE_REFUSAL,
    DISCLAIMER,
    NO_MATCH_MESSAGE,
    PERFORMANCE_REFUSAL,
    format_source_date,
)
from src.orchestrator import (
    COMPOSER_PLACEHOLDER,
    ERROR_MESSAGE,
    EXAMPLE_CHIPS,
    REDACTED_INPUT,
    TRACE_LABEL,
    WELCOME,
    AnswerMessage,
    OrchestrationError,
    answer,
    build_error_message,
    prepare,
    startup_check,
    user_visible_query,
)
from src.retriever import Hit, RetrievalResult

FLEXI_URL = "https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth"
ELSS_URL = "https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth"
DATE = "2026-12-13"
FOOTER = "Last updated from sources: 13 Dec 2026"
APP_PATH = Path(__file__).resolve().parent.parent / "src" / "app.py"


def hit(
    text: str = "HDFC Flexi Cap Direct Plan Growth — Expense ratio: 0.74%",
    *,
    field: str = "expense_ratio",
    url: str = FLEXI_URL,
    score: float = 0.91,
    chunk_id: str = "hdfc_flexi_cap::expense_ratio::0",
) -> Hit:
    return Hit(
        chunk_id=chunk_id,
        doc_id="hdfc_flexi_cap",
        scheme="HDFC Flexi Cap Direct Plan Growth",
        field=field,
        score=score,
        raw_score=score,
        source_url=url,
        text=text,
    )


def result(
    hits: list[Hit] | None = None,
    *,
    status: str = "ok",
    notes: list[str] | None = None,
    scheme: str | None = "HDFC Flexi Cap Direct Plan Growth",
) -> RetrievalResult:
    hits = [hit()] if hits is None else hits
    top = hits[0].score if hits else 0.0
    return RetrievalResult(
        query="test query",
        resolved_scheme=scheme,
        hits=hits,
        top_score=top,
        status=status,  # type: ignore[arg-type]
        notes=notes or [],
        trace={},
    )


def fake_retrieval(monkeypatch, value: RetrievalResult) -> list[dict]:
    calls: list[dict] = []

    def _retrieve(query, **kwargs):
        calls.append({"query": query, **kwargs})
        return value

    monkeypatch.setattr("src.orchestrator.retrieve", _retrieve)
    return calls


def fail_if_called(*args, **kwargs):
    raise AssertionError("this stage must not be reached")


# --------------------------------------------------------------------------
# message contract
# --------------------------------------------------------------------------


def test_message_object_has_exactly_the_ui_contract():
    row = AnswerMessage("assistant", "text", FLEXI_URL, "13 Dec 2026", {}).to_row()
    assert set(row) == {"role", "text", "citation", "last_updated", "trace"}


def test_every_answer_citation_is_one_of_the_five_permitted_urls(monkeypatch):
    fake_retrieval(monkeypatch, result())
    monkeypatch.setattr(
        "src.orchestrator.stream_answer",
        lambda *args, **kwargs: iter(["The expense ratio is 0.74%."]),
    )
    message = prepare("expense ratio?", fetched_at=DATE)
    final = message.finalize("The expense ratio is 0.74%.")
    assert final.citation in ALLOWED_URLS
    assert final.last_updated == "13 Dec 2026"
    assert final.text.endswith(".")


# --------------------------------------------------------------------------
# PII handling
# --------------------------------------------------------------------------


def test_pii_refusal_happens_before_retrieval_and_never_enters_the_message(
    monkeypatch,
):
    monkeypatch.setattr("src.orchestrator.retrieve", fail_if_called)
    raw = "My PAN is ABCDE1234F"
    prepared = prepare(raw, fetched_at=DATE)

    assert prepared.immediate is not None
    assert prepared.query == ""
    row = prepared.immediate.to_row()
    assert row["trace"]["rule"] == "pii"
    assert row["trace"]["status"] == "refused"
    assert row["citation"] == AMC_OVERVIEW_URL
    assert row["last_updated"] == "13 Dec 2026"
    assert raw not in str(row)
    assert "ABCDE1234F" not in str(row)
    assert user_visible_query(prepared, raw) == REDACTED_INPUT


def test_low_confidence_never_reaches_the_generator(monkeypatch):
    fake_retrieval(
        monkeypatch,
        result(status="low_confidence", notes=["top score 0.2 is below floor"]),
    )
    monkeypatch.setattr("src.orchestrator.stream_answer", fail_if_called)

    prepared = prepare("what is the weather?", fetched_at=DATE)
    assert prepared.immediate is not None
    row = prepared.immediate.to_row()
    assert row["text"] == NO_MATCH_MESSAGE
    assert row["citation"] == AMC_OVERVIEW_URL
    assert row["trace"]["status"] == "low_confidence"
    assert row["trace"]["rule"] == "low_confidence"
    assert row["trace"]["notes"]


def test_out_of_corpus_status_renders_the_amc_template(monkeypatch):
    fake_retrieval(monkeypatch, result(hits=[], status="out_of_corpus", scheme=None))
    monkeypatch.setattr("src.orchestrator.stream_answer", fail_if_called)

    row = prepare("HDFC Gold Fund", fetched_at=DATE).immediate.to_row()
    assert row["text"] == NO_MATCH_MESSAGE
    assert row["citation"] == AMC_OVERVIEW_URL
    assert row["trace"]["rule"] == "out_of_corpus"


# --------------------------------------------------------------------------
# refusals
# --------------------------------------------------------------------------


def test_advice_refusal_has_prd_copy_one_link_and_footer(monkeypatch):
    monkeypatch.setattr("src.orchestrator.retrieve", fail_if_called)
    prepared = prepare("Should I buy HDFC Flexi Cap?", fetched_at=DATE)
    row = prepared.immediate.to_row()

    assert row["text"] == ADVICE_REFUSAL
    assert row["citation"] == AMC_OVERVIEW_URL
    assert row["last_updated"] == "13 Dec 2026"
    assert row["trace"] == {
        "rule": "advice",
        "status": "refused",
        "hits": [],
        "notes": [],
    }
    assert user_visible_query(prepared, "Should I buy HDFC Flexi Cap?") == (
        "Should I buy HDFC Flexi Cap?"
    )


def test_performance_refusal_links_the_scheme_page(monkeypatch):
    monkeypatch.setattr("src.orchestrator.retrieve", fail_if_called)
    row = prepare("What are the returns of HDFC Flexi Cap?", fetched_at=DATE).immediate.to_row()
    assert row["text"] == PERFORMANCE_REFUSAL
    assert row["citation"] == FLEXI_URL
    assert row["trace"]["rule"] == "performance"


# --------------------------------------------------------------------------
# generation path
# --------------------------------------------------------------------------


def test_ok_path_streams_prose_only_then_appends_validated_source(monkeypatch):
    fake_retrieval(monkeypatch, result())
    captured: list[dict] = []

    def fake_stream(query, hits, fetched_at, **kwargs):
        captured.append({"query": query, "hits": hits, "fetched_at": fetched_at})
        yield "The expense ratio is "
        yield "0.74%."

    monkeypatch.setattr("src.orchestrator.stream_answer", fake_stream)

    prepared = prepare("What is the expense ratio?", fetched_at=DATE)
    assert prepared.needs_generation
    chunks = list(prepared.stream())
    assert chunks == ["The expense ratio is ", "0.74%."]
    assert all("http" not in chunk and "Last updated" not in chunk for chunk in chunks)

    message = prepared.finalize("".join(chunks))
    assert message.text == "The expense ratio is 0.74%."
    assert message.citation == FLEXI_URL
    assert message.last_updated == "13 Dec 2026"
    assert message.trace["status"] == "ok"
    assert len(message.trace["hits"]) == 1
    assert captured[0]["fetched_at"] == DATE
    assert captured[0]["query"] == "What is the expense ratio?"


def test_answer_headless_is_the_same_pipeline(monkeypatch):
    fake_retrieval(monkeypatch, result())
    monkeypatch.setattr(
        "src.orchestrator.stream_answer",
        lambda *args, **kwargs: iter(["The expense ratio is 0.74%."]),
    )
    message = answer("What is the expense ratio?", fetched_at=DATE)
    assert message.text == "The expense ratio is 0.74%."
    assert message.citation == FLEXI_URL
    assert message.last_updated == "13 Dec 2026"


def test_context_is_capped_at_three_chunks_even_if_retrieval_returns_four(
    monkeypatch,
):
    fourth = hit(
        "HDFC Flexi Cap Direct Plan Growth — Min. SIP: ₹100",
        field="min_sip",
        chunk_id="hdfc_flexi_cap::min_sip::0",
    )
    fake_retrieval(monkeypatch, result([hit(), hit(), hit(), fourth]))
    monkeypatch.setattr(
        "src.orchestrator.stream_answer",
        lambda *args, **kwargs: iter(["The expense ratio is 0.74%."]),
    )
    prepared = prepare("expense ratio?", fetched_at=DATE)
    assert len(prepared.context_hits) == 3
    message = prepared.finalize("The expense ratio is 0.74%.")
    assert len(message.trace["hits"]) == 3
    assert all(row["field"] != "min_sip" for row in message.trace["hits"])


def test_unsourced_number_downgrades_and_the_trace_says_so(monkeypatch):
    fake_retrieval(monkeypatch, result())
    monkeypatch.setattr(
        "src.orchestrator.stream_answer",
        lambda *args, **kwargs: iter(["The expense ratio is 0.99%."]),
    )
    message = answer("expense ratio?", fetched_at=DATE)
    assert message.text == NO_MATCH_MESSAGE
    assert message.citation == AMC_OVERVIEW_URL
    assert message.last_updated == "13 Dec 2026"
    assert message.trace["status"] == "no_match"
    assert message.trace["rule"] == "grounding"


# --------------------------------------------------------------------------
# failures
# --------------------------------------------------------------------------


def test_generator_error_has_generic_copy_context_link_and_no_stack(monkeypatch):
    fake_retrieval(monkeypatch, result())
    prepared = prepare("expense ratio?", fetched_at=DATE)
    exc = GeneratorError("SDK said: secret internal detail", retryable=True)

    message = build_error_message(prepared, exc)
    assert message.text == ERROR_MESSAGE
    assert "secret" not in message.text
    assert message.citation == FLEXI_URL
    assert message.last_updated is None
    assert message.trace["rule"] == "generator_error"
    assert message.trace["status"] == "error"
    assert message.trace["retryable"] is True


def test_error_without_retrieval_still_links_the_amc_overview():
    message = build_error_message(None, RuntimeError("offline"))
    assert message.citation == AMC_OVERVIEW_URL
    assert message.trace["retryable"] is False
    assert message.trace["hits"] == []


def test_startup_requires_a_key(monkeypatch):
    monkeypatch.setattr(
        "src.orchestrator.settings",
        SimpleNamespace(groq_api_key=None),
    )
    with pytest.raises(OrchestrationError, match="GROQ_API_KEY"):
        startup_check()


def test_startup_surfaces_a_stale_index(monkeypatch):
    monkeypatch.setattr(
        "src.orchestrator.settings",
        SimpleNamespace(groq_api_key="test"),
    )
    monkeypatch.setattr(
        "src.orchestrator.assert_index_matches_manifest",
        lambda: (_ for _ in ()).throw(EmbedderError("chunks.jsonl was edited")),
    )
    with pytest.raises(EmbedderError, match="edited"):
        startup_check()


def test_startup_passes_with_key_and_matching_index(monkeypatch):
    monkeypatch.setattr(
        "src.orchestrator.settings",
        SimpleNamespace(groq_api_key="test"),
    )
    monkeypatch.setattr(
        "src.orchestrator.assert_index_matches_manifest", lambda: None
    )
    startup_check()


# --------------------------------------------------------------------------
# Streamlit shell
# --------------------------------------------------------------------------


def test_static_ui_constants_match_the_prd():
    import src.app as app

    assert DISCLAIMER == "Facts-only. No investment advice."
    assert len(EXAMPLE_CHIPS) == 3
    assert any("expense ratio" in chip.lower() for chip in EXAMPLE_CHIPS)
    assert any("lock-in" in chip.lower() for chip in EXAMPLE_CHIPS)
    assert any("statement" in chip.lower() for chip in EXAMPLE_CHIPS)
    assert COMPOSER_PLACEHOLDER.startswith("Ask about expense ratio")
    assert app.WELCOME == WELCOME
    assert app.TRACE_LABEL == TRACE_LABEL
    assert app.SOURCE_LABEL == "Official source · Groww"
    # Mobile/accessibility rules are CSS contracts, not AppTest assertions.
    assert "max-width: 780px" in app._CSS
    assert "row-reverse" in app._CSS
    assert "focus-visible" in app._CSS
    assert "@media (max-width: 480px)" in app._CSS


requires_key = pytest.mark.skipif(
    not settings.groq_api_key,
    reason="AppTest startup validates GROQ_API_KEY; refusal tests still run",
)


@pytest.fixture
def app_test():
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(APP_PATH), default_timeout=120).run()
    assert not at.exception
    return at


@requires_key
def test_cold_start_has_welcome_three_chips_disclaimer_and_composer(app_test):
    assert app_test.title[0].value == WELCOME
    labels = [button.label for button in app_test.button]
    assert labels == list(EXAMPLE_CHIPS)
    assert app_test.chat_input[0].placeholder == COMPOSER_PLACEHOLDER
    assert app_test.session_state["messages"] == []
    captions = [caption.value for caption in app_test.caption]
    assert any(caption.startswith(DISCLAIMER) for caption in captions)
    body = " ".join(block.value for block in app_test.markdown)
    assert DISCLAIMER in body  # footer, second copy
    assert f"Snapshot: {format_source_date(manifest_fetched_at())}" in body


@requires_key
def test_advice_turn_renders_template_link_and_still_shows_disclaimer(app_test):
    app_test.chat_input[0].set_value("Should I buy HDFC Flexi Cap?").run()
    assert not app_test.exception
    messages = app_test.session_state["messages"]
    assert messages[0]["text"] == "Should I buy HDFC Flexi Cap?"
    assert messages[1]["text"] == ADVICE_REFUSAL
    assert messages[1]["citation"] == AMC_OVERVIEW_URL
    assert messages[1]["trace"]["rule"] == "advice"
    assert any(DISCLAIMER in c.value for c in app_test.caption)
    assert app_test.button[0].label == "Clear chat" or any(
        button.label == "Clear chat" for button in app_test.button
    )


@requires_key
def test_pii_turn_is_redacted_in_the_visible_transcript(app_test):
    app_test.chat_input[0].set_value("My PAN is ABCDE1234F").run()
    assert not app_test.exception
    messages = app_test.session_state["messages"]
    assert messages[0]["text"] == REDACTED_INPUT
    assert messages[1]["trace"]["rule"] == "pii"
    assert "ABCDE1234F" not in str(messages)
    rendered = " ".join(block.value for block in app_test.markdown)
    assert "ABCDE1234F" not in rendered
    assert REDACTED_INPUT in rendered
