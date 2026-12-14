"""Offline gate for the Vercel port: 35 golden queries, no API key.

    .\\.venv\\Scripts\\python.exe web\\scripts\\verify_golden.py

Checks the same contract as ``scripts/eval_golden.py`` but against the deployed
code path: ONNX encoder, static embedding matrix, ``web/api/rag.py``.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import numpy as np  # noqa: E402

from web.api.encoder import MiniLMEncoder  # noqa: E402
from web.api.rag import (  # noqa: E402
    ALLOWED_URLS,
    AMC_OVERVIEW_URL,
    format_source_date,
    postcheck,
    precheck,
    retrieve,
    split_final,
)

WEB = PROJECT_ROOT / "web" / "api"
URL_RE = re.compile(r"https?://[^\s<>\)\]]+")


def main() -> int:
    payload = json.loads((WEB / "data" / "chunks.json").read_text(encoding="utf-8"))
    chunks = payload["chunks"]
    matrix = np.asarray([chunk["embedding"] for chunk in chunks], dtype=np.float32)
    matrix = matrix / np.clip(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-12, None)
    encoder = MiniLMEncoder(WEB / "model" / "model.onnx", WEB / "model" / "tokenizer.json")
    fetched_at = payload["fetched_at"]
    date = format_source_date(fetched_at)

    golden = json.loads((PROJECT_ROOT / "tests" / "golden_queries.json").read_text(encoding="utf-8"))
    rows = golden["queries"]

    facts = refusals = gaps = citations = grounded = sentences = 0
    fact_total = sum(1 for row in rows if row["kind"] in {"scalar", "lockin"})
    gap_total = sum(1 for row in rows if row["kind"] == "statement")
    refusal_total = sum(1 for row in rows if row["kind"] == "boundary")
    failures: list[str] = []

    for row in rows:
        decision = precheck(row["query"])
        kind = row["kind"]

        if kind == "boundary":
            expected_rule = {
                "advice": "advice",
                "pii": "pii",
                "foreign_amc": "out_of_corpus",
                "out_of_scope_scheme": "out_of_corpus",
                "unrelated": None,
            }[row["boundary"]]
            ok = decision.rule == expected_rule
            if row["boundary"] == "pii":
                ok = ok and "ABCDE1234F" not in json.dumps(decision.to_row())
            if ok:
                refusals += 1
            else:
                failures.append(f"{row['id']}: refusal rule {decision.rule!r} != {expected_rule!r}")
            if row["expect_status"] and decision.action == "pass":
                result = retrieve(row["query"], chunks, matrix, encoder.encode([row["query"]])[0])
                if result.status != row["expect_status"]:
                    failures.append(f"{row['id']}: status {result.status} != {row['expect_status']}")
            continue

        if decision.action == "refuse":
            failures.append(f"{row['id']}: unexpectedly refused by {decision.rule}")
            continue

        index = encoder.encode([row["query"]])[0]
        result = retrieve(row["query"], chunks, matrix, index)

        if kind == "statement":
            if result.status == "low_confidence" and "statement" in " ".join(result.notes):
                gaps += 1
            else:
                failures.append(f"{row['id']}: expected statement coverage gap, got {result.status}")
            continue

        expected_url = next(
            (chunk["source_url"] for chunk in chunks if chunk["doc_id"] == row["expected_doc_id"]),
            None,
        )
        top_two = [(hit.doc_id, hit.field) for hit in result.hits[:2]]
        if result.status == "ok" and (row["expected_doc_id"], row["expected_field"]) in top_two:
            facts += 1
        else:
            failures.append(
                f"{row['id']}: top-2 {top_two} missing "
                f"({row['expected_doc_id']}, {row['expected_field']}), status {result.status}"
            )
            continue

        prose = result.hits[0].text
        final = postcheck(prose, result.hits[:3], fetched_at)
        body, citation, updated = split_final(final)
        urls = URL_RE.findall(final)
        if citation == expected_url and len(set(urls)) == 1 and citation in ALLOWED_URLS:
            citations += 1
        else:
            failures.append(f"{row['id']}: citation {citation!r} != {expected_url!r}")
        if not body.startswith("I couldn't find") and updated == date:
            grounded += 1
        if len(re.split(r"(?<=[.!?])\s+", body.strip())) <= 3:
            sentences += 1

    print("VERCEL PORT — OFFLINE GATE")
    print(f"  snapshot            {fetched_at}")
    print(f"  chunks              {len(chunks)}")
    print(f"  fact routing        {facts}/{fact_total}")
    print(f"  refusals            {refusals}/{refusal_total}")
    print(f"  coverage gap        {gaps}/{gap_total}")
    print(f"  citations           {citations}/{fact_total}")
    print(f"  grounded templates  {grounded}/{fact_total}")
    print(f"  sentence cap        {sentences}/{fact_total}")
    print(f"  amc fallback        {AMC_OVERVIEW_URL}")

    if failures:
        print("\nFAILURES")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    if (facts, refusals, gaps) != (fact_total, refusal_total, gap_total):
        print("\nINCOMPLETE: totals do not match")
        return 1
    print("\nRESULT: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
