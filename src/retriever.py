"""Phase 4 — Retrieval stage.

Given a question, choose the right chunks and tell the truth about confidence.

Two failure modes matter more than recall here:

* **Cross-scheme blending** — answering an ELSS question with a Large Cap chunk
  because the prose looks similar. The fix is a metadata filter on ``scheme``
  (architecture §6.4 step 3), plus a resolver that refuses to guess when the
  query names someone else's fund.
* **False confidence** — a high cosine score for a question the corpus cannot
  answer. The fix is an explicit similarity floor, and honest statuses for
  foreign AMCs and HDFC schemes outside the frozen five pages.

Score direction is the silent killer the plan warns about: Chroma reports
cosine *distance*, so every score here goes through
``embedder.similarity_from_distance`` — one conversion, imported, never
re-derived.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from typing import Literal

from src.config import settings
from src.constants import PAGE_BY_DOC_ID
from src.embedder import EmbedderError, embed_texts, get_collection, similarity_from_distance

Status = Literal["ok", "low_confidence", "out_of_corpus"]

FIELD_BOOST = 0.05

#: AC "log which chunks were selected". INFO is emitted only when the caller
#: opts in (the CLI does; tests use ``caplog``), so importing this module stays
#: silent for scripts that only need the return value.
logger = logging.getLogger("mf_faq.retrieval")

#: Alias → doc_id. Matching is longest-alias-first so "flexi cap" wins over
#: "flexi" and "largecap" is not shadowed by "large".
SCHEME_ALIASES: dict[str, tuple[str, ...]] = {
    "hdfc_large_cap": ("large cap", "largecap", "bluechip"),
    "hdfc_flexi_cap": ("flexi cap", "flexicap", "flexi", "equity fund"),
    "hdfc_elss": ("elss", "tax saver", "tax saving", "tax savings", "lock-in fund"),
    "hdfc_mid_cap": ("mid cap", "midcap"),
}

#: Other AMCs. A query naming one of these is not answerable from this corpus,
#: even if it also contains an alias such as "bluechip" (the SBI case in the
#: Phase 4 verify step). Kept deliberately small and explicit.
FOREIGN_AMC_MARKERS: tuple[str, ...] = (
    "sbi",
    "icici",
    "axis",
    "kotak",
    "nippon",
    "mirae",
    "quant",
    "parag parikh",
    "ppfas",
    "uti",
    "aditya birla",
    "franklin",
    "templeton",
    "dsp",
    "tata",
    "motilal oswal",
    "bandhan",
    "canara robeco",
    "idfc",
    "invesco",
    "edelweiss",
    "hsbc",
    "jm financial",
    "lic",
    "pgim",
    "sundaram",
    "navi",
    "whiteoak",
    "bajaj",
    "shriram",
    "union mutual fund",
    "baroda",
    "mahindra manulife",
    "trustmf",
)

#: HDFC categories the five-page snapshot does not cover. Distinguishing these
#: from "unrelated question" gives the UI an honest out-of-corpus answer rather
#: than a generic low-confidence one.
OUT_OF_SCOPE_MARKERS: tuple[str, ...] = (
    "gold",
    "silver",
    "liquid",
    "overnight",
    "money market",
    "debt",
    "bond",
    "gilt",
    "hybrid",
    "balanced advantage",
    "arbitrage",
    "index fund",
    "nifty 50",
    "nifty next 50",
    "sensex",
    "banking",
    "psu",
    "pharma",
    "infrastructure",
    "multi asset",
    "retirement",
    "children",
    "credit risk",
    "corporate bond",
    "dynamic bond",
    "short duration",
    "ultra short",
    "low duration",
    "focused",
    "value fund",
    "contra",
    "dividend yield",
    "business cycle",
    "manufacturing",
    "housing",
    "consumption",
    "transportation",
    "defence",
    "small cap",
    "micro cap",
)

#: Query keyword → field the user is probably asking about (architecture §6.4
#: step 5). A boost, never a filter: a correct answer filed under ``other`` must
#: still surface.
FIELD_KEYWORDS: dict[str, str] = {
    "expense": "expense_ratio",
    "expense ratio": "expense_ratio",
    "ter": "expense_ratio",
    "exit": "exit_load",
    "exit load": "exit_load",
    "sell": "exit_load",
    "redeem": "exit_load",
    "redemption": "exit_load",
    "sip": "min_sip",
    "systematic": "min_sip",
    "lock": "lock_in",
    "lock in": "lock_in",
    "risk": "riskometer",
    "riskometer": "riskometer",
    "benchmark": "benchmark",
    "index": "benchmark",
    "statement": "statement_download",
    "manager": "fund_manager",
    "fund manager": "fund_manager",
    "managed by": "fund_manager",
    "nav": "nav",
    "aum": "aum",
    "assets": "aum",
    "launch": "launch_date",
    "inception": "launch_date",
    "minimum investment": "min_investment",
    "min investment": "min_investment",
    "first investment": "min_investment",
}

_NORMALISE_RE = re.compile(r"[^a-z0-9]+")


class RetrievalError(RuntimeError):
    """Raised when a query cannot be run at all (bad input or missing index)."""


@dataclass(frozen=True)
class Hit:
    """One retrieved chunk, with both the raw and boosted score."""

    chunk_id: str
    doc_id: str
    scheme: str
    field: str
    score: float
    raw_score: float
    source_url: str
    text: str
    boosted: bool = False

    def to_row(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class RetrievalResult:
    """Architecture §5.4 contract, plus a trace for the UI panel."""

    query: str
    resolved_scheme: str | None
    hits: list[Hit]
    top_score: float
    status: Status
    notes: list[str] = field(default_factory=list)
    trace: dict = field(default_factory=dict)

    def to_row(self) -> dict:
        return {
            "query": self.query,
            "resolved_scheme": self.resolved_scheme,
            "hits": [hit.to_row() for hit in self.hits],
            "top_score": self.top_score,
            "status": self.status,
            "notes": list(self.notes),
            "trace": self.trace,
        }


# --------------------------------------------------------------------------
# text handling
# --------------------------------------------------------------------------


def normalise(text: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace.

    Applied identically to queries and aliases so "lock-in" and "lock in"
    cannot disagree.
    """
    return " ".join(_NORMALISE_RE.sub(" ", text.lower()).split())


@lru_cache(maxsize=1)
def _alias_table() -> tuple[tuple[str, str], ...]:
    """(normalised alias, doc_id), longest alias first."""
    pairs = [
        (normalise(alias), doc_id)
        for doc_id, aliases in SCHEME_ALIASES.items()
        for alias in aliases
    ]
    pairs.sort(key=lambda pair: (-len(pair[0]), pair[1]))
    return tuple(pairs)


@lru_cache(maxsize=1)
def _foreign_patterns() -> tuple[re.Pattern[str], ...]:
    return tuple(_phrase_pattern(normalise(marker)) for marker in FOREIGN_AMC_MARKERS)


@lru_cache(maxsize=1)
def _out_of_scope_patterns() -> tuple[re.Pattern[str], ...]:
    return tuple(_phrase_pattern(normalise(marker)) for marker in OUT_OF_SCOPE_MARKERS)


@lru_cache(maxsize=1)
def _field_patterns() -> tuple[tuple[re.Pattern[str], str], ...]:
    return tuple(
        (_phrase_pattern(normalise(keyword)), target)
        for keyword, target in FIELD_KEYWORDS.items()
    )


@lru_cache(maxsize=None)
def _phrase_pattern(phrase: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w){re.escape(phrase)}(?!\w)")


def _matches(patterns: tuple[re.Pattern[str], ...], normalized: str) -> bool:
    return any(pattern.search(normalized) for pattern in patterns)


def _field_hints(normalized: str) -> set[str]:
    return {target for pattern, target in _field_patterns() if pattern.search(normalized)}


def names_foreign_amc(query: str) -> bool:
    """True when the query names a non-HDFC AMC.

    Public because Phase 5B's out-of-corpus check needs the same judgement and
    must not grow a second, divergent list.
    """
    return _matches(_foreign_patterns(), normalise(query))


def names_out_of_scope_scheme(query: str) -> bool:
    """True when the query names an HDFC category outside the snapshot."""
    return _matches(_out_of_scope_patterns(), normalise(query))


# --------------------------------------------------------------------------
# scheme resolution
# --------------------------------------------------------------------------


def resolve_scheme(query: str) -> str | None:
    """Return the full scheme name to filter on, or ``None``.

    ``None`` is the honest answer for "not sure": the caller retrieves
    unfiltered and lets the score floor decide. Naming another AMC always
    resolves to ``None`` — an alias like "bluechip" must not smuggle an SBI
    question into HDFC Large Cap.
    """
    normalized = normalise(query)
    if not normalized or names_foreign_amc(query):
        return None
    for alias, doc_id in _alias_table():
        if _phrase_pattern(alias).search(normalized):
            return PAGE_BY_DOC_ID[doc_id].scheme
    return None


# --------------------------------------------------------------------------
# search
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class _RawHit:
    chunk_id: str
    doc_id: str
    scheme: str
    field: str
    similarity: float
    source_url: str
    text: str


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def _search(collection, vector: list[float], k: int, where: dict | None) -> list[_RawHit]:
    response = collection.query(
        query_embeddings=[vector],
        n_results=min(k, max(collection.count(), 1)),
        where=where,
        include=["documents", "metadatas", "distances"],
    )
    ids = response["ids"][0]
    documents = response["documents"][0]
    metadatas = response["metadatas"][0]
    distances = response["distances"][0]

    hits: list[_RawHit] = []
    for chunk_id, document, metadata, distance in zip(
        ids, documents, metadatas, distances
    ):
        hits.append(
            _RawHit(
                chunk_id=chunk_id,
                doc_id=str(metadata["doc_id"]),
                scheme=str(metadata["scheme"]),
                field=str(metadata["field"]),
                similarity=_clamp01(similarity_from_distance(distance)),
                source_url=str(metadata["source_url"]),
                text=document or "",
            )
        )
    return hits


def _has_field(collection, field_name: str) -> bool:
    got = collection.get(where={"field": field_name}, include=[])
    return bool(got.get("ids"))


# --------------------------------------------------------------------------
# public API
# --------------------------------------------------------------------------


def retrieve(query: str, k: int | None = None, collection=None) -> RetrievalResult:
    """Retrieve the best chunks for ``query`` and classify confidence.

    ``status`` is one of:

    * ``ok`` — at least one hit is above the similarity floor;
    * ``low_confidence`` — nothing reliable in the corpus, or the query names a
      foreign AMC / asks for the documented statement-download gap;
    * ``out_of_corpus`` — an HDFC scheme the frozen snapshot does not contain.
    """
    if not isinstance(query, str) or not query.strip():
        raise RetrievalError("query must be a non-empty string")

    query = query.strip()
    k = settings.retrieval_top_k if k is None else int(k)
    if k < 1:
        raise RetrievalError(f"k must be >= 1, got {k}")

    active = get_collection() if collection is None else collection

    if active.count() == 0:
        raise RetrievalError("active collection is empty; rebuild the index")

    normalized = normalise(query)
    foreign = names_foreign_amc(query)
    out_of_scope = not foreign and names_out_of_scope_scheme(query)
    scheme = None if out_of_scope else resolve_scheme(query)
    normalized_hints = _field_hints(normalized)
    statement_gap = (
        "statement_download" in normalized_hints
        and not _has_field(active, "statement_download")
    )

    vector = embed_texts([query])[0]

    steps: list[dict] = []
    if scheme:
        raw_hits = _search(active, vector, k, where={"scheme": scheme})
        steps.append(
            {"stage": "filtered", "where": {"scheme": scheme}, "count": len(raw_hits)}
        )
        if len(raw_hits) < 2:
            raw_hits = _search(active, vector, k, where=None)
            steps.append({"stage": "unfiltered_fallback", "count": len(raw_hits)})
    else:
        raw_hits = _search(active, vector, k, where=None)
        steps.append({"stage": "unfiltered", "count": len(raw_hits)})

    hits: list[Hit] = []
    for raw in raw_hits:
        boosted = raw.field in normalized_hints
        score = _clamp01(raw.similarity + FIELD_BOOST) if boosted else raw.similarity
        hits.append(
            Hit(
                chunk_id=raw.chunk_id,
                doc_id=raw.doc_id,
                scheme=raw.scheme,
                field=raw.field,
                score=score,
                raw_score=raw.similarity,
                source_url=raw.source_url,
                text=raw.text,
                boosted=boosted,
            )
        )
    hits.sort(key=lambda hit: hit.score, reverse=True)

    top_score = hits[0].score if hits else 0.0
    notes: list[str] = []

    if foreign:
        status: Status = "low_confidence"
        notes.append(
            "query names a non-HDFC AMC; this corpus covers HDFC Mutual Fund only"
        )
    elif out_of_scope:
        status = "out_of_corpus"
        notes.append(
            "query names an HDFC scheme outside the five-page snapshot"
        )
    elif statement_gap:
        status = "low_confidence"
        notes.append(
            "statement-download content is not in the corpus (documented coverage gap)"
        )
    elif not hits or top_score < settings.retrieval_min_score:
        status = "low_confidence"
        notes.append(
            f"top score {top_score:.3f} is below the "
            f"{settings.retrieval_min_score:.2f} floor"
        )
    else:
        status = "ok"

    trace = {
        "steps": steps,
        "field_hints": sorted(normalized_hints),
        "threshold": settings.retrieval_min_score,
        "field_boost": FIELD_BOOST,
        "statement_gap": statement_gap,
        "foreign_amc": foreign,
        "out_of_scope": out_of_scope,
    }

    result = RetrievalResult(
        query=query,
        resolved_scheme=scheme,
        hits=hits,
        top_score=top_score,
        status=status,
        notes=notes,
        trace=trace,
    )
    _log_selection(result)
    return result


def _log_selection(result: RetrievalResult) -> None:
    """Log the chunks that were selected, their scores and their URLs.

    One line per query makes the audit trail greppable without writing the user's
    text anywhere: Phase 7 requires that ``logs/`` hold no query text or PII, so
    only the decision (scheme, status, chunk ids, scores, URLs) is recorded.
    """
    if not logger.isEnabledFor(logging.INFO):
        return
    selected = "; ".join(
        f"{hit.chunk_id} score={hit.score:.3f} raw={hit.raw_score:.3f} {hit.source_url}"
        for hit in result.hits
    )
    logger.info(
        "status=%s scheme=%r top=%.3f hits=[%s]",
        result.status,
        result.resolved_scheme,
        result.top_score,
        selected,
    )


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def _print_result(result: RetrievalResult) -> None:
    print(f"query          : {result.query}")
    print(f"resolved_scheme: {result.resolved_scheme or '-'}")
    print(f"status         : {result.status}")
    print(f"top_score      : {result.top_score:.3f}")
    print(f"field_hints    : {', '.join(result.trace.get('field_hints') or []) or '-'}")
    for note in result.notes:
        print(f"note           : {note}")
    print()
    if not result.hits:
        print("no hits.")
        return
    print(f"{'#':<3}{'score':>7}{'raw':>7}  {'field':<18}{'scheme':<46}chunk")
    for index, hit in enumerate(result.hits):
        preview = " ".join(hit.text.split())
        if len(preview) > 96:
            preview = preview[:93] + "..."
        marker = "*" if hit.boosted else " "
        print(
            f"{index:<3}{hit.score:>7.3f}{hit.raw_score:>7.3f}{marker} "
            f"{hit.field:<18}{hit.scheme:<46}{preview}"
        )
    if result.status != "ok":
        print("\nno answer will be served; orchestration renders the no-match template.")


def _cli_log_handler() -> logging.Handler:
    """stderr handler so the selection audit trail is visible in a demo."""
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("retrieval: %(message)s"))
    return handler


def main(argv: list[str] | None = None) -> int:
    import argparse

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="Stage 4 — retrieve facts for a query.")
    parser.add_argument("query", help="natural-language question")
    parser.add_argument("--k", type=int, default=None, help="number of hits (default 4)")
    parser.add_argument("--json", action="store_true", help="emit the full result as JSON")
    args = parser.parse_args(argv)

    handler = _cli_log_handler()
    previous_level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        return _run_cli(args)
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous_level)


def _run_cli(args) -> int:
    try:
        result = retrieve(args.query, k=args.k)
    except (RetrievalError, EmbedderError) as exc:
        print(f"retrieval failed: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result.to_row(), ensure_ascii=False, indent=2))
    else:
        _print_result(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
