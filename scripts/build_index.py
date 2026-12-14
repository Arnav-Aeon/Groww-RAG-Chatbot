"""Phase 3 — one-command index build (PRD AC-3).

Pipeline: loader → chunker → embedder. Every stage stays individually runnable;
this script exists only so "rebuild the index" is one command instead of three.

    python scripts/build_index.py            # reuse snapshot, rebuild index
    python scripts/build_index.py --refresh  # re-fetch corpus first
    python scripts/build_index.py --verify   # check active index, build nothing
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Running as a script puts scripts/ on sys.path, not the project root.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from src.chunker import chunk_all
from src.embedder import assert_index_matches_manifest, build_index
from src.loader import load_all


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build the Chroma index: load → chunk → embed."
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="re-fetch the five source pages before rebuilding",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="only check that the active index matches the corpus",
    )
    args = parser.parse_args(argv)

    if args.verify:
        info = assert_index_matches_manifest()
        print(f"index ok       : {info.name} ({info.chunk_count} chunks)")
        return 0

    manifest = load_all(refresh=args.refresh)
    print(f"corpus_version : {manifest['corpus_version']}")

    chunks_path = chunk_all()
    chunk_lines = sum(1 for line in chunks_path.read_text(encoding="utf-8").splitlines() if line)
    print(f"chunks         : {chunk_lines}  ({chunks_path.name})")

    info = build_index(chunks_path)
    print(f"collection     : {info.name}")
    print(f"embedding_model: {info.embedding_model}")
    print(f"chunker_version: {info.chunker_version}")
    print(f"built_at       : {info.built_at}")
    print("index ready.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
