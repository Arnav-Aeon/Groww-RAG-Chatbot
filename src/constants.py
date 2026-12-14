"""Frozen corpus definition — the compliance boundary of this project.

PRD §5 permits exactly five Groww pages. This module is the only place those
URLs are written down; everything downstream imports from here rather than
accepting a user-supplied source. Changing this tuple changes what the product
is allowed to answer, so it is intentionally a constant, not configuration.
"""

from __future__ import annotations

from dataclasses import dataclass


AMC_NAME = "HDFC Mutual Fund"


@dataclass(frozen=True)
class SourcePage:
    """One permitted corpus page."""

    doc_id: str
    scheme: str
    category: str
    url: str


SOURCE_PAGES: tuple[SourcePage, ...] = (
    SourcePage(
        doc_id="hdfc_amc_overview",
        scheme="HDFC Mutual Fund",
        category="AMC Overview",
        url="https://groww.in/mutual-funds/amc/hdfc-mutual-funds",
    ),
    SourcePage(
        doc_id="hdfc_large_cap",
        scheme="HDFC Large Cap Fund Direct Growth",
        category="Large Cap",
        url="https://groww.in/mutual-funds/hdfc-large-cap-fund-direct-growth",
    ),
    SourcePage(
        doc_id="hdfc_flexi_cap",
        scheme="HDFC Flexi Cap Direct Plan Growth",
        category="Flexi Cap",
        url="https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth",
    ),
    SourcePage(
        doc_id="hdfc_elss",
        scheme="HDFC ELSS Tax Saver Fund Direct Plan Growth",
        category="ELSS",
        url="https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth",
    ),
    SourcePage(
        doc_id="hdfc_mid_cap",
        scheme="HDFC Mid Cap Fund Direct Growth",
        category="Mid Cap",
        url="https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth",
    ),
)

PAGE_BY_DOC_ID: dict[str, SourcePage] = {p.doc_id: p for p in SOURCE_PAGES}

#: Every URL the assistant may cite. Used by tests to prove no internal links
#: or assets leaked into the corpus (PRD §5 hard rule).
ALLOWED_URLS: frozenset[str] = frozenset(p.url for p in SOURCE_PAGES)

#: Fallback target for out-of-corpus and no-match answers (architecture §6.4).
AMC_OVERVIEW_URL = PAGE_BY_DOC_ID["hdfc_amc_overview"].url

#: Closed vocabulary for chunk `field` metadata (architecture §5.2). Order is
#: also the deterministic emit order used by the chunker.
FIELD_VOCABULARY: tuple[str, ...] = (
    "description",
    "expense_ratio",
    "exit_load",
    "min_sip",
    "min_investment",
    "lock_in",
    "riskometer",
    "benchmark",
    "fund_manager",
    "nav",
    "aum",
    "launch_date",
    "statement_download",
    "amc_overview",
    "other",
)

BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
