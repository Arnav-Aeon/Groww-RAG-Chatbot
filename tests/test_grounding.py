"""Phase 5B — AC-5/AC-11: citation, length, numbers, footer.

These tests need no model and no key: ``postcheck`` is pure string-in/string-out,
which is the point of keeping the answer contract out of the prompt.
"""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from src.constants import AMC_OVERVIEW_URL
from src.guardrails import (
    NO_MATCH_MESSAGE,
    format_source_date,
    numeric_tokens,
    postcheck,
    split_sentences,
)

URL_A = "https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth"
URL_B = "https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth"
URL_RE = re.compile(r"https?://[^\s<>\)\]]+")
DATE = "2026-12-13"
FOOTER = f"Last updated from sources: {format_source_date(DATE)}"


def hit(text: str, url: str = URL_A, field: str = "expense_ratio"):
    return SimpleNamespace(chunk_id=f"x::{field}::0", field=field, source_url=url, text=text)


def body_of(final: str) -> str:
    return final.split("\n\n", 1)[0]


# --- numeric allow-list ---------------------------------------------------


def test_percent_spacing_is_tolerated():
    final = postcheck(
        "The expense ratio is 0.77 %.",
        [hit("Expense ratio: 0.77% for the Direct plan.")],
        DATE,
    )
    assert NO_MATCH_MESSAGE not in final
    assert "0.77 %" in final


def test_comma_grouping_and_currency_are_tolerated():
    final = postcheck(
        "The AUM is ₹16,845.53 Cr.",
        [hit("AUM: ₹16845.53 Cr")],
        DATE,
    )
    assert NO_MATCH_MESSAGE not in final


def test_invented_number_is_replaced_with_no_match():
    final = postcheck(
        "The expense ratio is 0.45%.",
        [hit("Expense ratio: 0.77%")],
        DATE,
    )
    assert NO_MATCH_MESSAGE in final
    assert "0.45" not in final
    assert final.count(AMC_OVERVIEW_URL) == 1
    assert final.endswith(FOOTER)


def test_rounded_number_is_not_a_source_number():
    final = postcheck(
        "The expense ratio is 0.8%.",
        [hit("Expense ratio: 0.77%")],
        DATE,
    )
    assert NO_MATCH_MESSAGE in final


def test_snapshot_date_numbers_are_allowed():
    final = postcheck(
        "As of 13 Dec 2026, the expense ratio is 0.77%.",
        [hit("Expense ratio: 0.77%")],
        DATE,
    )
    assert NO_MATCH_MESSAGE not in final


def test_numbers_inside_urls_are_not_treated_as_claims():
    final = postcheck(
        "See https://example.com/999 for details; the expense ratio is 0.77%.",
        [hit("Expense ratio: 0.77%")],
        DATE,
    )
    assert NO_MATCH_MESSAGE not in final
    assert "999" not in final
    assert final.count(URL_A) == 1


def test_numeric_token_normalisation():
    assert numeric_tokens("0.77 %") == numeric_tokens("₹0.77")
    assert numeric_tokens("1,500") == numeric_tokens("1500")
    assert numeric_tokens("01") == numeric_tokens("1")


# --- citation (rule 5) ----------------------------------------------------


def test_citation_is_added_when_the_model_omits_it():
    final = postcheck("The expense ratio is 0.77%.", [hit("Expense ratio: 0.77%")], DATE)
    assert len(URL_RE.findall(final)) == 1
    assert URL_A in final


def test_multiple_urls_collapse_to_the_top_hit():
    text = f"The expense ratio is 0.77%. See {URL_B} and https://example.com/x."
    final = postcheck(text, [hit("Expense ratio: 0.77%")], DATE)
    assert len(URL_RE.findall(final)) == 1
    assert URL_A in final
    assert URL_B not in final
    assert "example.com" not in final


def test_a_single_valid_non_top_citation_is_kept():
    text = f"The lock-in is 3 years. See {URL_B}."
    final = postcheck(
        text,
        [hit("Lock-in: 3 years", url=URL_A, field="lock_in"), hit("Lock-in: 3 years", url=URL_B, field="lock_in")],
        DATE,
    )
    assert URL_B in final
    assert URL_A not in final


def test_foreign_citation_is_replaced_by_the_top_hit():
    final = postcheck(
        "The expense ratio is 0.77%. See https://example.com/made-up.",
        [hit("Expense ratio: 0.77%")],
        DATE,
    )
    assert "example.com" not in final
    assert final.count(URL_A) == 1


def test_markdown_link_is_stripped_but_the_prose_survives():
    final = postcheck(
        f"The expense ratio is 0.77%. See [the page]({URL_B}).",
        [hit("Expense ratio: 0.77%")],
        DATE,
    )
    assert "the page" in final
    assert "](" not in final
    assert URL_A in final
    assert URL_B not in final


# --- length (rule 6) ------------------------------------------------------


def test_more_than_three_sentences_are_truncated():
    text = (
        "The expense ratio is 0.77%. "
        "The exit load is 1%. "
        "The minimum SIP is ₹100. "
        "The benchmark is NIFTY 100. "
        "The riskometer is high."
    )
    final = postcheck(
        text,
        [hit("Expense ratio: 0.77%; Exit load: 1%; Min. SIP: ₹100; Benchmark: NIFTY 100; Riskometer: high")],
        DATE,
    )
    assert len(split_sentences(body_of(final))) == 3
    assert "NIFTY" not in body_of(final)


def test_max_sentences_is_configurable():
    final = postcheck(
        "The expense ratio is 0.77%. The exit load is 1%.",
        [hit("Expense ratio: 0.77%; Exit load: 1%")],
        DATE,
        max_sentences=1,
    )
    assert len(split_sentences(body_of(final))) == 1


def test_abbreviations_do_not_create_false_sentence_breaks():
    final = postcheck(
        "Min. SIP is ₹100. Exit load is 1%.",
        [hit("Min. SIP: ₹100; Exit load: 1%")],
        DATE,
    )
    assert "Min. SIP is ₹100." in body_of(final)
    assert len(split_sentences(body_of(final))) == 2


# --- footer (rule 8) ------------------------------------------------------


def test_footer_is_rewritten_to_the_manifest_date():
    final = postcheck(
        "The expense ratio is 0.77%.\nLast updated from sources: 01 Jan 2020",
        [hit("Expense ratio: 0.77%")],
        DATE,
    )
    assert final.endswith(FOOTER)
    assert "01 Jan 2020" not in final
    assert final.count("Last updated from sources:") == 1


def test_footer_is_added_once_when_missing():
    final = postcheck("The expense ratio is 0.77%.", [hit("Expense ratio: 0.77%")], DATE)
    assert final.count("Last updated from sources:") == 1
    assert final.endswith(FOOTER)


# --- shape / robustness ---------------------------------------------------


def test_empty_answer_becomes_no_match():
    for text in ("", "   ", None):
        final = postcheck(text, [hit("Expense ratio: 0.77%")], DATE)
        assert NO_MATCH_MESSAGE in final
        assert final.endswith(FOOTER)


def test_no_match_still_has_one_link_and_footer():
    final = postcheck("The expense ratio is 9.99%.", [hit("Expense ratio: 0.77%")], DATE)
    assert len(URL_RE.findall(final)) == 1
    assert AMC_OVERVIEW_URL in final
    assert final.endswith(FOOTER)


def test_postcheck_is_idempotent():
    once = postcheck(
        f"The expense ratio is 0.77%. See {URL_B}.",
        [hit("Expense ratio: 0.77%")],
        DATE,
    )
    twice = postcheck(once, [hit("Expense ratio: 0.77%")], DATE)
    assert twice == once


def test_no_hits_still_produces_a_safe_answer():
    final = postcheck("The expense ratio is 0.77%.", [], DATE)
    assert NO_MATCH_MESSAGE in final
    assert AMC_OVERVIEW_URL in final


def test_final_shape_is_prose_url_footer():
    final = postcheck("The expense ratio is 0.77%.", [hit("Expense ratio: 0.77%")], DATE)
    body, rest = final.split("\n\n", 1)
    url, footer = rest.rsplit("\n", 1)
    assert body == "The expense ratio is 0.77%."
    assert url == URL_A
    assert footer == FOOTER
