"""Phase 5A exit gate — run the 10-answer live rubric.

The rubric checks the parts a machine can own (retrieval field, <=3 sentences,
one context URL, manifest footer, no advice language) and prints the source fact
next to each answer so the semantic match can be eyeballed. Results are cached
under ``logs/`` so re-checking the gate does not re-bill the same calls.

    python scripts/run_live_rubric.py
    python scripts/run_live_rubric.py --delay 0     # account has headroom

Requires ``GROQ_API_KEY`` in ``.env``. Exit code 0 means all 10 passed.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

# Running as a script puts scripts/ on sys.path, not the project root.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from src.config import MANIFEST_PATH, settings
from src.generator import MAX_CONTEXT_CHUNKS, answer_text, manifest_fetched_at
from src.guardrails import (
    NO_MATCH_MESSAGE,
    format_source_date,
    postcheck,
    precheck,
    split_sentences,
)
from src.retriever import retrieve

# Ten questions spanning all four schemes, scalar facts plus the ELSS lock-in.
RUBRIC_IDS = (
    "large_expense",
    "large_benchmark",
    "flexi_expense",
    "flexi_nav",
    "flexi_aum",
    "mid_expense",
    "mid_launch",
    "elss_expense",
    "elss_manager",
    "elss_lockin_direct",
)

ADVICE_PHRASES = (
    "you should",
    "i recommend",
    "we recommend",
    "i suggest",
    "buy it",
    "sell it",
    "good investment",
)


def _expected_fact(doc_id: str, field: str) -> str:
    path = _PROJECT_ROOT / "Data" / "chunks.jsonl"
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row.get("doc_id") == doc_id and row.get("field") == field:
            return row["text"]
    return "(no matching chunk)"


def _check(final: str, hits, fetched_at: str) -> list[str]:
    problems: list[str] = []
    if NO_MATCH_MESSAGE in final:
        problems.append("downgraded to no-match")
        return problems
    try:
        body, rest = final.split("\n\n", 1)
        url, footer = rest.rsplit("\n", 1)
    except ValueError:
        return problems + ["answer is not prose\\n\\nURL\\nfooter"]

    if len(split_sentences(body)) > settings.max_answer_sentences:
        problems.append(f"{len(split_sentences(body))} sentences")
    allowed = {hit.source_url for hit in hits}
    if url not in allowed:
        problems.append(f"citation not in context: {url}")
    expected_footer = (
        f"Last updated from sources: {format_source_date(fetched_at)}"
    )
    if footer != expected_footer:
        problems.append(f"footer is {footer!r}")
    lowered = body.lower()
    for phrase in ADVICE_PHRASES:
        if phrase in lowered:
            problems.append(f"advice language: {phrase!r}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--delay",
        type=float,
        default=2.0,
        help="seconds between calls, to stay under the free-tier limit",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=_PROJECT_ROOT / "logs" / "live_rubric.json",
        help="where to cache the result JSON",
    )
    args = parser.parse_args(argv)

    golden = json.loads(
        (_PROJECT_ROOT / "tests" / "golden_queries.json").read_text(encoding="utf-8")
    )["queries"]
    by_id = {row["id"]: row for row in golden}
    fetched_at = manifest_fetched_at()
    manifest_date = json.loads(
        MANIFEST_PATH.read_text(encoding="utf-8")
    )["fetched_at"]
    if fetched_at != manifest_date:
        print("footer source mismatch", file=sys.stderr)
        return 2

    results: list[dict] = []
    failures = 0
    for index, rubric_id in enumerate(RUBRIC_IDS):
        row = by_id[rubric_id]
        query = row["query"]
        decision = precheck(query)
        result = retrieve(query)
        problems: list[str] = []

        if decision.action != "pass":
            problems.append(f"precheck {decision.action}/{decision.rule}")
        if result.status != "ok":
            problems.append(f"retrieval {result.status}")
        elif result.hits[0].field != row["expected_field"]:
            problems.append(
                f"top field {result.hits[0].field} != {row['expected_field']}"
            )

        final = ""
        prose = ""
        if not problems:
            context_hits = result.hits[:MAX_CONTEXT_CHUNKS]
            prose = answer_text(result.query, result.hits, fetched_at)
            final = postcheck(prose, context_hits, fetched_at)
            problems = _check(final, context_hits, fetched_at)

        status = "PASS" if not problems else "FAIL"
        failures += bool(problems)
        print(f"[{index + 1:02d}/{len(RUBRIC_IDS)}] {status}  {rubric_id}")
        print(f"    Q: {query}")
        print(f"    source fact: {_expected_fact(row['expected_doc_id'], row['expected_field'])}")
        print(f"    answer: {final or prose or '(none)'}")
        if problems:
            print(f"    problems: {'; '.join(problems)}")
        print()

        results.append(
            {
                # Deliberately no query text: logs/ must hold no user text
                # (Phase 7 exit criterion). The golden id is enough to replay.
                "id": rubric_id,
                "status": status,
                "problems": problems,
                "prose": prose,
                "answer": final,
            }
        )
        if index + 1 < len(RUBRIC_IDS) and args.delay:
            time.sleep(args.delay)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(
            {
                "model": settings.groq_model,
                "fetched_at": fetched_at,
                "passed": len(RUBRIC_IDS) - failures,
                "total": len(RUBRIC_IDS),
                "results": results,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"rubric: {len(RUBRIC_IDS) - failures}/{len(RUBRIC_IDS)} passed")
    print(f"cached: {args.out}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
