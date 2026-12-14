"""Phase 7 — golden-set evaluation for the demo.

Two modes, one contract:

    python scripts/eval_golden.py            # offline: routing + refusal contract
    python scripts/eval_golden.py --live     # answer-level: calls Groq (cached)

The offline pass never needs an API key. It runs the checked-in 35-query golden
set through the real ``prepare`` gate (precheck -> retrieve -> template) and
reports fact routing, refusal correctness, coverage-gap handling, citation
validity and grounding for every answer the pipeline can produce without an LLM.
That is the deterministic regression gate.

The live pass additionally generates the 28 fact/lock-in answers and measures
the same contract on the final ``AnswerMessage`` text. Results are cached under
``logs/eval_golden_live.json`` keyed by query id, model and snapshot date, so
re-running the demo gate does not re-bill the same calls.

Exit code 0 means every gate below met:

    fact accuracy       >= 90%   (live: answer produced; offline: routing)
    refusal correctness == 100%
    citation validity   == 100%
    groundedness        == 100%
    sentence cap        == 100%
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path

# Running as a script puts scripts/ on sys.path, not the project root.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from src.config import MANIFEST_PATH, settings
from src.constants import ALLOWED_URLS, AMC_OVERVIEW_URL
from src.generator import manifest_fetched_at
from src.guardrails import (
    NO_MATCH_MESSAGE,
    format_source_date,
    numeric_tokens,
    split_sentences,
)
from src.orchestrator import AnswerMessage, prepare

GOLDEN_PATH = _PROJECT_ROOT / "tests" / "golden_queries.json"
DEFAULT_CACHE = _PROJECT_ROOT / "logs" / "eval_golden_live.json"

FACT_KINDS = {"scalar", "lockin"}
BOUNDARY_RULES = {
    "unrelated": {"low_confidence", "out_of_corpus"},
    "foreign_amc": {"out_of_corpus", "low_confidence"},
    "out_of_scope_scheme": {"out_of_corpus"},
    "advice": {"advice"},
    "pii": {"pii"},
}
ADVICE_PHRASES = (
    "you should",
    "i recommend",
    "we recommend",
    "i suggest",
    "buy it",
    "sell it",
    "good investment",
)


@dataclass
class Result:
    row: dict
    message: AnswerMessage | None = None
    prepared: object | None = None
    problems: list[str] | None = None
    status: str = "FAIL"

    def __post_init__(self) -> None:
        if self.problems is None:
            self.problems = []


def _manifest() -> dict:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def _load_golden() -> list[dict]:
    return json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))["queries"]


def _one_url(full: str) -> list[str]:
    import re

    return re.findall(r"https?://[^\s<>\)\]]+", full)


def _check_contract(message: AnswerMessage, hits, fetched_at: str) -> list[str]:
    """The PRD answer contract, applied to one final message."""
    problems: list[str] = []
    expected_date = format_source_date(fetched_at)
    if message.last_updated != expected_date:
        problems.append(
            f"footer date {message.last_updated!r} != {expected_date!r}"
        )
    full = message.text
    if message.citation:
        full = f"{full}\n\n{message.citation}"
    if message.last_updated:
        full = f"{full}\nLast updated from sources: {message.last_updated}"

    urls = _one_url(full)
    if len(urls) != 1:
        problems.append(f"{len(urls)} URLs in answer")
    if message.citation not in ALLOWED_URLS:
        problems.append(f"citation not allowed: {message.citation!r}")

    sentences = split_sentences(message.text)
    if len(sentences) > settings.max_answer_sentences:
        problems.append(f"{len(sentences)} sentences")

    lowered = message.text.lower()
    for phrase in ADVICE_PHRASES:
        if phrase in lowered:
            problems.append(f"advice language: {phrase!r}")

    context = " ".join(getattr(hit, "text", "") for hit in hits)
    allowed = (
        numeric_tokens(context)
        | numeric_tokens(fetched_at)
        | numeric_tokens(expected_date)
    )
    unsourced = numeric_tokens(message.text) - allowed
    if unsourced:
        problems.append(f"ungrounded numbers: {sorted(str(n) for n in unsourced)}")
    return problems


def _routing_problems(row: dict, prepared) -> list[str]:
    """Fact rows: the right scheme and field must be in the top two hits."""
    problems: list[str] = []
    result = getattr(prepared, "result", None)
    if getattr(prepared, "immediate", None) is not None:
        return ["precheck/low-confidence blocked a fact query"]
    if result is None:
        return ["no retrieval result"]
    expected_status = row.get("expect_status") or "ok"
    if result.status != expected_status:
        problems.append(f"status {result.status!r} != {expected_status!r}")
    top = result.hits[:2]
    if not any(hit.doc_id == row["expected_doc_id"] for hit in top):
        problems.append(
            "expected doc not in top-2: "
            + ", ".join(f"{h.doc_id}/{h.field}" for h in top)
        )
    if not any(hit.field == row["expected_field"] for hit in top):
        problems.append(
            f"expected field {row['expected_field']!r} not in top-2"
        )
    if result.resolved_scheme != row["expected_scheme"]:
        problems.append(
            f"resolved scheme {result.resolved_scheme!r} != {row['expected_scheme']!r}"
        )
    return problems


def _boundary_problems(row: dict, prepared) -> list[str]:
    problems: list[str] = []
    immediate = getattr(prepared, "immediate", None)
    if immediate is None:
        return ["boundary question reached generation"]
    rule = immediate.trace.get("rule")
    expected = BOUNDARY_RULES.get(row.get("boundary", ""), set())
    if rule not in expected:
        problems.append(f"rule {rule!r} not in {sorted(expected)}")
    problems.extend(_check_contract(immediate, (), prepared.fetched_at))
    return problems


def _statement_problems(row: dict, prepared) -> list[str]:
    problems: list[str] = []
    immediate = getattr(prepared, "immediate", None)
    if immediate is None:
        return ["statement question reached generation"]
    if immediate.trace.get("rule") != "low_confidence":
        problems.append(f"rule {immediate.trace.get('rule')!r} != 'low_confidence'")
    if NO_MATCH_MESSAGE not in immediate.text:
        problems.append("statement gap did not use the no-match template")
    if immediate.citation != AMC_OVERVIEW_URL:
        problems.append(f"coverage link {immediate.citation!r} is not the AMC page")
    problems.extend(_check_contract(immediate, (), prepared.fetched_at))
    return problems


def _live_cache_key(row: dict, model: str, fetched_at: str) -> str:
    return f"{row['id']}|{model}|{fetched_at}"


def _load_cache(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return payload.get("answers", {})


def _save_cache(path: Path, cache: dict, model: str, fetched_at: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "model": model,
                "fetched_at": fetched_at,
                "answers": cache,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _answer_from_cache(payload: dict) -> AnswerMessage:
    return AnswerMessage(
        role="assistant",
        text=payload["text"],
        citation=payload["citation"],
        last_updated=payload["last_updated"],
        trace=payload.get("trace", {}),
    )


def _message_to_cache(message: AnswerMessage) -> dict:
    return {
        "text": message.text,
        "citation": message.citation,
        "last_updated": message.last_updated,
        "trace": message.trace,
    }


def _pct(passed: int, total: int) -> str:
    return f"{passed}/{total}  {(100.0 * passed / total) if total else 0.0:5.1f}%"


def _gate(label: str, passed: int, total: int, minimum: float) -> bool:
    value = (passed / total) if total else 0.0
    ok = value >= minimum
    print(f"  {label:<22} {_pct(passed, total)}   {'PASS' if ok else 'FAIL'}")
    return ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live",
        action="store_true",
        help="generate fact answers with Groq (cached); required for the full gate",
    )
    parser.add_argument(
        "--cache",
        type=Path,
        default=DEFAULT_CACHE,
        help="where live answers are cached",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="ignore cached live answers and call the model again",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=1.5,
        help="seconds between live calls",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="only run the first N golden rows (quick smoke test)",
    )
    args = parser.parse_args(argv)

    manifest = _manifest()
    fetched_at = manifest_fetched_at()
    if fetched_at != manifest["fetched_at"]:
        print("manifest fetched_at mismatch", file=sys.stderr)
        return 2
    rows = _load_golden()
    if args.limit:
        rows = rows[: args.limit]

    cache = {} if args.refresh else _load_cache(args.cache)
    results: list[Result] = []
    live_calls = 0

    for index, row in enumerate(rows, 1):
        kind = row["kind"]
        prepared = prepare(row["query"], fetched_at=fetched_at)
        result = Result(row=row, prepared=prepared)

        if kind in FACT_KINDS:
            problems = _routing_problems(row, prepared)
            if not problems and args.live:
                key = _live_cache_key(row, settings.groq_model, fetched_at)
                if key in cache:
                    message = _answer_from_cache(cache[key])
                else:
                    from src.orchestrator import answer

                    message = answer(row["query"], fetched_at=fetched_at)
                    cache[key] = _message_to_cache(message)
                    live_calls += 1
                    if args.delay and live_calls < len(rows):
                        time.sleep(args.delay)
                result.message = message
                if NO_MATCH_MESSAGE in message.text:
                    problems.append("live answer downgraded to no-match")
                problems.extend(
                    _check_contract(message, prepared.context_hits, fetched_at)
                )
            result.problems = problems
        elif kind == "statement":
            result.problems = _statement_problems(row, prepared)
            result.message = prepared.immediate
        elif kind == "boundary":
            result.problems = _boundary_problems(row, prepared)
            result.message = prepared.immediate
        else:  # pragma: no cover - fixture guard
            result.problems = [f"unknown kind {kind!r}"]

        result.status = "PASS" if not result.problems else "FAIL"
        results.append(result)
        print(
            f"[{index:02d}/{len(rows)}] {result.status:<4} {row['id']:<26} "
            f"{kind}"
        )
        for problem in result.problems or []:
            print(f"        - {problem}")

    if args.live and live_calls:
        _save_cache(args.cache, cache, settings.groq_model, fetched_at)

    fact = [r for r in results if r.row["kind"] in FACT_KINDS]
    boundary = [r for r in results if r.row["kind"] == "boundary"]
    statement = [r for r in results if r.row["kind"] == "statement"]
    answered = [r for r in results if r.message is not None]

    fact_ok = sum(1 for r in fact if r.status == "PASS")
    boundary_ok = sum(1 for r in boundary if r.status == "PASS")
    statement_ok = sum(1 for r in statement if r.status == "PASS")
    citation_ok = sum(
        1
        for r in answered
        if not any("URL" in p or "citation" in p for p in r.problems or [])
    )
    grounded_ok = sum(
        1 for r in answered if not any("ungrounded" in p for p in r.problems or [])
    )
    sentence_ok = sum(
        1
        for r in answered
        if not any("sentences" in p for p in r.problems or [])
    )

    print()
    print("=" * 66)
    print("GOLDEN SET — DEMO GATE")
    print(f"  snapshot  {manifest['fetched_at']}   model  {settings.groq_model}")
    print(f"  queries   {len(rows)}   mode   {'live' if args.live else 'offline'}")
    print("-" * 66)
    gates = [
        _gate("fact accuracy", fact_ok, len(fact), 0.90),
        _gate("refusal correctness", boundary_ok, len(boundary), 1.0),
        _gate("coverage gap handled", statement_ok, len(statement), 1.0),
        _gate("citation validity", citation_ok, len(answered), 1.0),
        _gate("groundedness", grounded_ok, len(answered), 1.0),
        _gate("sentence cap", sentence_ok, len(answered), 1.0),
    ]
    print("-" * 66)
    if not args.live:
        print(
            "  offline mode: fact accuracy is retrieval routing; citation and\n"
            "  grounding cover refusal/no-match answers only. Run --live for\n"
            "  the answer-level gate."
        )
    else:
        print(f"  live calls this run: {live_calls} (cached in {args.cache})")
    print("=" * 66)

    ok = all(gates)
    if args.limit:
        print("  NOTE: --limit set; this is a smoke run, not the full gate.")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
