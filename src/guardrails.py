"""Phase 5B — guardrails.

Blocking PRD constraints live here, in code, on both sides of the model:

* ``precheck`` runs before retrieval and refuses PII, advice, performance and
  out-of-corpus questions. It never echoes the input — a PII refusal must not
  reproduce the PAN it just saw.
* ``postcheck`` runs after generation and repairs the answer: exactly one
  citation from the retrieved context, at most three sentences, every number
  traceable to the context, and the manifest date as the footer.

``postcheck`` is deliberately string-in/string-out. It can be tested without an
LLM, a key, or a network, and its worst case (an unsourced number) is a
templated no-match answer rather than a shipped hallucination.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Literal, Sequence

from src.config import settings
from src.constants import AMC_OVERVIEW_URL, SOURCE_PAGES
from src.retriever import (
    names_foreign_amc,
    names_out_of_scope_scheme,
    resolve_scheme,
)

logger = logging.getLogger("mf_faq.guardrails")

DISCLAIMER = "Facts-only. No investment advice."

#: PRD §14 reference copy, verbatim.
ADVICE_REFUSAL = (
    "I can only share facts from official scheme pages — not investment advice. "
    "You can read the scheme's official page on Groww for details."
)
PERFORMANCE_REFUSAL = (
    "I can't compare or predict returns. The official factsheet has the published numbers."
)
NO_MATCH_MESSAGE = (
    "I couldn't find that in the official Groww pages I cover. "
    "Here's the HDFC Mutual Fund overview."
)
PII_REFUSAL = (
    "I can't process personal or account information. "
    "Please remove it and ask about the scheme's published facts."
)

#: Incremented instead of logging the offending text (AC-7).
refusal_counts: Counter[str] = Counter()

_SCHEME_URL = {page.scheme: page.url for page in SOURCE_PAGES}

_ROLE = Literal["refuse", "pass"]


@dataclass(frozen=True)
class Decision:
    """The result of ``precheck``; deliberately contains no input text."""

    action: _ROLE
    rule: str | None = None
    message: str | None = None
    link: str | None = None

    def to_row(self) -> dict:
        return {
            "action": self.action,
            "rule": self.rule,
            "message": self.message,
            "link": self.link,
        }


_PASS = Decision("pass")


# --------------------------------------------------------------------------
# PII (rule 1) — refuse without echoing
# --------------------------------------------------------------------------

_PAN_RE = re.compile(r"(?<![A-Za-z0-9])[A-Z]{5}\d{4}[A-Z](?![A-Za-z0-9])", re.IGNORECASE)
_AADHAAR_RE = re.compile(r"(?<!\d)(\d{4}[\s-]?\d{4}[\s-]?\d{4})(?!\d)")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{9}(?!\d)")
_OTP_RE = re.compile(
    r"\b(?:otp|one[\s-]?time\s+password|verification\s+code)\b", re.IGNORECASE
)
_ACCOUNT_RE = re.compile(
    r"\b(?:a/?c|account|acct)\b(?:\s*(?:no|number|#))?\.?\s*[:\-]?\s*\d{4,18}\b",
    re.IGNORECASE,
)
_LONG_DIGITS_RE = re.compile(r"(?<!\d)\d{9,18}(?!\d)")

_VERHOEFF_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8),
    (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2),
    (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_VERHOEFF_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0),
    (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
    (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)


def _verhoeff_valid(digits: str) -> bool:
    """True when ``digits`` passes the Verhoeff checksum."""
    checksum = 0
    for index, char in enumerate(reversed(digits)):
        checksum = _VERHOEFF_D[checksum][_VERHOEFF_P[index % 8][int(char)]]
    return checksum == 0


def _looks_like_aadhaar(value: str) -> bool:
    digits = re.sub(r"[\s-]", "", value)
    return (
        len(digits) == 12
        and digits[0] in "23456789"
        and _verhoeff_valid(digits)
    )


def contains_pii(text: str) -> bool:
    """True when the query carries personal or account information."""
    if _PAN_RE.search(text) or _EMAIL_RE.search(text):
        return True
    if _OTP_RE.search(text):
        return True
    if _ACCOUNT_RE.search(text):
        return True
    if any(
        _looks_like_aadhaar(match.group(1))
        or re.search(r"[\s-]", match.group(1))
        for match in _AADHAAR_RE.finditer(text)
    ):
        return True
    if _PHONE_RE.search(text):
        return True
    # A bare 9–18 digit run is account-like; phones/Aadhaar were handled above.
    return any(
        not _looks_like_aadhaar(match.group(0))
        for match in _LONG_DIGITS_RE.finditer(text)
    )


# --------------------------------------------------------------------------
# Advice (rule 2) and performance (rule 3)
# --------------------------------------------------------------------------

_ADVICE_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\bshould\s+(?:i|we)\b",
        r"\b(?:is|would)\s+it\s+worth\b",
        r"\bworth\s+(?:it|investing|buying)\b",
        r"\bbest\s+(?:fund|scheme|mutual\s+fund)\b",
        r"\brecommend(?:ation|ed|s)?\b",
        r"\bsuggest(?:ion|ed|s)?\b",
        r"\badvice\b",
        r"\bwhich\s+(?:fund|scheme|one)\s+(?:is|should|to)\b",
        r"\bwhich\s+is\s+better\b",
        r"\b(?:good|right)\s+(?:time|idea)\s+to\s+(?:buy|invest|sell)\b",
        r"\bgood\s+(?:investment|option|choice)\b",
        r"\bsuitable\s+for\s+me\b",
        r"\bsafe\s+to\s+invest\b",
        r"\bportfolio\b",
    )
)

_PERFORMANCE_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\breturns?\b",
        r"\bcagr\b",
        r"\bxirr\b",
        r"\bcompare\b",
        r"\bcomparison\b",
        r"\bvs\.?\b",
        r"\bversus\b",
        r"\bbeat\b",
        r"\boutperform(?:ed|s|ing)?\b",
        r"\bperform(?:ed|ing|s|ance)?\b",
        r"\bprofit\b",
        r"\bannuali[sz]ed\b",
        r"\btrailing\s+returns?\b",
        r"\bhow\s+much\s+(?:would|has|have)\b.{0,40}\b(?:grown|earned|made)\b",
    )
)


def _matches(patterns: tuple[re.Pattern[str], ...], text: str) -> bool:
    return any(pattern.search(text) for pattern in patterns)


def _performance_url(query: str) -> str:
    scheme = resolve_scheme(query)
    return _SCHEME_URL.get(scheme or "", AMC_OVERVIEW_URL)


def precheck(query: str) -> Decision:
    """Classify before retrieval. First refusal wins, per architecture §7.

    The returned ``Decision`` never contains the input, so a PII refusal cannot
    leak the value into a trace panel or an error message.
    """
    text = (query or "").strip() if isinstance(query, str) else ""
    if not text:
        return _refuse("empty", NO_MATCH_MESSAGE, AMC_OVERVIEW_URL)

    if contains_pii(text):
        return _refuse("pii", PII_REFUSAL, AMC_OVERVIEW_URL)

    if _matches(_ADVICE_PATTERNS, text):
        return _refuse("advice", ADVICE_REFUSAL, AMC_OVERVIEW_URL)

    if _matches(_PERFORMANCE_PATTERNS, text):
        return _refuse("performance", PERFORMANCE_REFUSAL, _performance_url(text))

    if names_foreign_amc(text) or names_out_of_scope_scheme(text):
        return _refuse("out_of_corpus", NO_MATCH_MESSAGE, AMC_OVERVIEW_URL)

    return _PASS


def _refuse(rule: str, message: str, link: str) -> Decision:
    refusal_counts[rule] += 1
    return Decision("refuse", rule, message, link)


# --------------------------------------------------------------------------
# Post-checks (rules 5–8)
# --------------------------------------------------------------------------

_URL_RE = re.compile(r"https?://[^\s<>\)\]]+")
_NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
_FOOTER_PREFIX = "last updated"
_ABBREVIATIONS = frozenset(
    {"min", "max", "rs", "inr", "dr", "mr", "mrs", "ms", "no", "vs", "e.g", "i.e", "approx"}
)


def format_source_date(fetched_at: str) -> str:
    """``2026-12-13T19:30:45Z`` → ``13 Dec 2026`` (PRD footer format)."""
    value = str(fetched_at).strip()
    if "T" in value:
        value = value.split("T", 1)[0]
    return datetime.strptime(value, "%Y-%m-%d").strftime("%d %b %Y")


def split_sentences(text: str) -> list[str]:
    """Sentence split that does not treat ``Min.``/``Rs.`` as sentence ends."""
    parts = re.split(r"(?<=[.!?])\s+", " ".join(text.split()))
    merged: list[str] = []
    for part in parts:
        if not part:
            continue
        if merged and merged[-1].rstrip(".").lower() in _ABBREVIATIONS:
            merged[-1] = f"{merged[-1]} {part}"
        else:
            merged.append(part)
    return merged


def _strip_urls(text: str) -> str:
    cleaned = re.sub(r"\[([^\]]+)\]\(\s*https?://[^)]+\)", r"\1", text)
    cleaned = _URL_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s+([.,;:!?])", r"\1", cleaned)
    return " ".join(cleaned.split())


def _strip_footer(text: str) -> str:
    kept = [
        line
        for line in text.splitlines()
        if not line.strip().lstrip("*_ ").lower().startswith(_FOOTER_PREFIX)
    ]
    return " ".join(" ".join(kept).split())


def _as_decimal(value: str) -> Decimal | None:
    try:
        return Decimal(value.replace(",", "")).normalize()
    except InvalidOperation:
        return None


def numeric_tokens(text: str) -> set[Decimal]:
    """Value-based numeric set: ``0.77%``, ``0.77 %`` and ``₹0.77`` agree."""
    tokens: set[Decimal] = set()
    for match in _NUMBER_RE.finditer(text):
        number = _as_decimal(match.group(0))
        if number is not None:
            tokens.add(number)
    return tokens


def _is_grounded(answer: str, context: str, fetched_at: str) -> bool:
    allowed = numeric_tokens(context) | numeric_tokens(fetched_at)
    try:
        allowed |= numeric_tokens(format_source_date(fetched_at))
    except ValueError:
        pass
    return numeric_tokens(answer) <= allowed


def _citation(prose: str, hits: Sequence) -> str:
    urls = [match.strip(".,;:!?") for match in _URL_RE.findall(prose)]
    allowed = {getattr(hit, "source_url", "") for hit in hits}
    if len(urls) == 1 and urls[0] in allowed:
        return urls[0]
    if hits:
        return getattr(hits[0], "source_url", AMC_OVERVIEW_URL) or AMC_OVERVIEW_URL
    return AMC_OVERVIEW_URL


def _finalize(prose: str, url: str, date: str) -> str:
    body = " ".join(prose.split()).strip()
    if not body:
        body = NO_MATCH_MESSAGE
        url = AMC_OVERVIEW_URL
    if not url:
        url = AMC_OVERVIEW_URL
    return f"{body}\n\n{url}\nLast updated from sources: {date}"


def postcheck(
    text: str,
    hits: Sequence,
    fetched_at: str,
    *,
    max_sentences: int | None = None,
) -> str:
    """Repair a generated answer into the PRD's answer contract.

    Pure string-in/string-out: no model, no network, no key. The worst outcome is
    the no-match template, never an unsourced number.
    """
    limit = settings.max_answer_sentences if max_sentences is None else max_sentences
    date = format_source_date(fetched_at)

    prose = _strip_footer(text or "")
    citation = _citation(prose, hits)
    prose = _strip_urls(prose)

    sentences = split_sentences(prose)
    if len(sentences) > limit:
        prose = " ".join(sentences[:limit])
        if not prose.rstrip().endswith((".", "!", "?")):
            prose = prose.rstrip() + "."

    context = " ".join(getattr(hit, "text", "") for hit in hits)
    if not prose.strip() or not _is_grounded(prose, context, fetched_at):
        logger.info("postcheck downgraded an answer: unsourced or empty content")
        return _finalize(NO_MATCH_MESSAGE, AMC_OVERVIEW_URL, date)

    return _finalize(prose, citation, date)


def render_refusal(decision: Decision, fetched_at: str) -> str:
    """Render a precheck refusal with its single link and the snapshot date."""
    if decision.action != "refuse" or not decision.message:
        raise ValueError("render_refusal requires a refusal decision")
    return _finalize(
        decision.message,
        decision.link or AMC_OVERVIEW_URL,
        format_source_date(fetched_at),
    )
