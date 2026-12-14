"""Build the static assets the Vercel function needs.

Run from the project root:

    .\\.venv\\Scripts\\python.exe web\\scripts\\prepare_assets.py

Writes ``web/api/data/chunks.json`` (chunk metadata + 384-d unit vector) and a
trimmed ``web/api/data/manifest.json``. The vectors come from the *same* ONNX
encoder the function uses for queries, so cosine ranking is self-consistent and
there is no torch/Chroma at runtime.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from web.api.encoder import MiniLMEncoder  # noqa: E402

DATA = PROJECT_ROOT / "Data"
OUT = PROJECT_ROOT / "web" / "api" / "data"
MODEL = PROJECT_ROOT / "web" / "api" / "model"

REQUIRED = ("chunk_id", "doc_id", "scheme", "field", "source_url", "fetched_at", "text")


def main() -> int:
    manifest = json.loads((DATA / "manifest.json").read_text(encoding="utf-8"))
    fetched_at = str(manifest.get("fetched_at") or "").strip()
    if not fetched_at:
        raise SystemExit("manifest.json has no fetched_at")

    rows = [
        json.loads(line)
        for line in (DATA / "chunks.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not rows:
        raise SystemExit("chunks.jsonl is empty")

    for row in rows:
        missing = [key for key in REQUIRED if not row.get(key)]
        if missing:
            raise SystemExit(f"{row.get('chunk_id', '?')} is missing {missing}")

    versions = {row["chunker_version"] for row in rows}
    if len(versions) != 1:
        raise SystemExit(f"chunks.jsonl mixes chunker versions: {sorted(versions)}")

    encoder = MiniLMEncoder(MODEL / "model.onnx", MODEL / "tokenizer.json")
    matrix = encoder.encode([row["text"] for row in rows])
    if matrix.shape != (len(rows), 384):
        raise SystemExit(f"unexpected embedding shape {matrix.shape}")

    payload = {
        "corpus_version": manifest.get("corpus_version"),
        "fetched_at": fetched_at,
        "embedding_model": "sentence-transformers/all-MiniLM-L6-v2 (onnx int8)",
        "chunker_version": versions.pop(),
        "chunk_count": len(rows),
        "chunks": [
            {
                "chunk_id": row["chunk_id"],
                "doc_id": row["doc_id"],
                "scheme": row["scheme"],
                "field": row["field"],
                "source_url": row["source_url"],
                "fetched_at": row["fetched_at"],
                "category": row.get("category", ""),
                "text": row["text"],
                "embedding": [round(float(value), 6) for value in matrix[index]],
            }
            for index, row in enumerate(rows)
        ],
    }

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "chunks.json").write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    (OUT / "manifest.json").write_text(
        json.dumps(
            {
                "fetched_at": fetched_at,
                "corpus_version": manifest.get("corpus_version"),
                "pages": manifest.get("pages", []),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    size_kb = (OUT / "chunks.json").stat().st_size / 1024
    print(f"chunks        : {len(rows)}")
    print(f"dimensions    : {matrix.shape[1]}")
    print(f"fetched_at    : {fetched_at}")
    print(f"corpus_version: {manifest.get('corpus_version')}")
    print(f"chunks.json   : {size_kb:.0f} KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
