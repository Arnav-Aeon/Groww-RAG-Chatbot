"""Phase 3 — Embedding stage.

Turns ``Data/chunks.jsonl`` into a persisted, versioned Chroma collection that
proves *which* chunks and *which* model produced it.

Design decisions, each traceable to implementation.md Phase 3:

* **One model instance.** ``get_model()`` is ``lru_cache``-backed; Phase 4's
  retriever imports the same function so corpus and query embeddings are
  symmetric (AD-3). Loading the model twice would be both slow and subtly
  wrong if the two instances ever diverged.
* **Collection name embeds the corpus date** (``mf_faq_2026_12_13``). A new
  snapshot gets a new collection, so a rebuild is blue/green: the previous
  collection is left untouched until the new one is fully written and the
  ``chroma/ACTIVE`` pointer moves. A *same-name* collection that is stale (the
  chunks file was edited without a new snapshot) is replaced in place — there is
  no green copy to switch to, and the old index is already wrong; the startup
  guard refuses to serve it either way.
* **Same corpus ⇒ same name ⇒ idempotent rebuild.** Running the build twice
  never yields two collections with different names, and an already-correct
  collection is reused rather than rewritten.
* **Cosine space is explicit.** Chroma's default is L2 distance; we set
  ``hnsw.space=cosine`` at creation and expose one conversion function
  (``similarity_from_distance``). A flipped sign here fails silently, so the
  conversion lives in exactly one place for Phase 4 to reuse.
* **Metadata is flat scalars.** Chroma rejects nested values and ``None``, so
  every value is validated before insert rather than after a half-written
  collection.
"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

#: Keep HuggingFace's update check quiet: the weights are cached, and stderr
#: noise otherwise reads like a failure (and flips PowerShell exit codes).
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("HF_HUB_VERBOSITY", "error")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")

import chromadb
from chromadb.config import Settings as ChromaSettings

from src.config import (
    CHROMA_DIR,
    CHUNKS_PATH,
    MANIFEST_PATH,
    PROJECT_ROOT,
    ensure_dirs,
    settings,
)

COLLECTION_PREFIX = "mf_faq_"
ACTIVE_POINTER = CHROMA_DIR / "ACTIVE"
BATCH_SIZE = 32
VECTOR_DIM = 384

#: The six metadata keys fixed by architecture §5.3. Deliberately *only* these:
#: ``amc``/``tokens``/``chunker_version`` live in ``chunks.jsonl`` and the
#: collection metadata, not on every row.
CHROMA_METADATA_KEYS = (
    "doc_id",
    "scheme",
    "field",
    "source_url",
    "fetched_at",
    "category",
)

REQUIRED_CHUNK_KEYS = ("chunk_id", "text", "chunker_version", *CHROMA_METADATA_KEYS)

_COLLECTION_DATE_RE = re.compile(r"^\d{4}_\d{2}_\d{2}$")
_CORPUS_VERSION_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T")


class EmbedderError(RuntimeError):
    """Raised when an index cannot be built or trusted."""


@dataclass(frozen=True)
class IndexInfo:
    """What was built — the contract later phases report and assert against."""

    name: str
    chunk_count: int
    embedding_model: str
    chunker_version: str
    corpus_version: str
    built_at: str

    def to_row(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------------
# model
# --------------------------------------------------------------------------


@lru_cache(maxsize=1)
def get_model():
    """The single MiniLM instance shared by indexing and retrieval (AD-3)."""
    # Cached weights are used from the HF cache; disable the noisy symlink
    # warning Windows emits because it cannot create reflinks without dev mode.
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    try:
        from sentence_transformers import SentenceTransformer
        from transformers.utils import logging as hf_logging

        hf_logging.disable_progress_bar()
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise EmbedderError(
            "sentence-transformers is not installed. Run: "
            "python -m pip install -r requirements.txt"
        ) from exc
    try:
        model = SentenceTransformer(settings.embedding_model, device=None)
    except Exception as exc:  # network or cache failure
        raise EmbedderError(
            f"could not load embedding model {settings.embedding_model!r}: {exc}. "
            "The first run needs the ~90 MB MiniLM weights; pre-download them "
            "before an offline demo."
        ) from exc
    dim = model.get_embedding_dimension()
    if dim != VECTOR_DIM:
        raise EmbedderError(
            f"{settings.embedding_model} produced {dim}-d vectors, expected "
            f"{VECTOR_DIM}. Update VECTOR_DIM only with a deliberate model change."
        )
    return model


def embed_texts(texts: list[str]) -> list[list[float]]:
    """Normalised embeddings, batched exactly as Chroma upserts are."""
    if not texts:
        return []
    vectors = get_model().encode(
        texts,
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=False,
        batch_size=BATCH_SIZE,
    )
    return vectors.tolist()


def similarity_from_distance(distance: float) -> float:
    """Chroma cosine *distance* → cosine *similarity*.

    Chroma reports ``1 - cosine_similarity`` for ``hnsw.space=cosine``, so the
    conversion is a single subtraction. Phase 4 must import this rather than
    open-coding it — the sign error is silent and fatal.
    """
    return 1.0 - float(distance)


# --------------------------------------------------------------------------
# naming
# --------------------------------------------------------------------------


def collection_name(corpus_version: str) -> str:
    """``2026-12-13T19:30:46Z`` → ``mf_faq_2026_12_13``.

    Date granularity, never a timestamp: the same corpus must always map to the
    same collection name or the startup guard can never match.
    """
    if not isinstance(corpus_version, str) or not _CORPUS_VERSION_RE.match(corpus_version):
        raise EmbedderError(
            f"corpus_version {corpus_version!r} is not an ISO timestamp "
            "(expected e.g. '2026-12-13T19:30:46Z')"
        )
    date = corpus_version[:10].replace("-", "_")
    return f"{COLLECTION_PREFIX}{date}"


def active_collection_name() -> str:
    """Read ``chroma/ACTIVE`` and return the full collection name.

    The pointer stores only the date suffix (``2026_12_13``) so the documented
    verify command — ``'mf_faq_' + open('chroma/ACTIVE').read().strip()`` —
    works verbatim.
    """
    if not ACTIVE_POINTER.exists():
        raise EmbedderError(
            f"no active index at {_rel(ACTIVE_POINTER)}. "
            "Run: python scripts/build_index.py"
        )
    suffix = ACTIVE_POINTER.read_text(encoding="utf-8").strip()
    if not _COLLECTION_DATE_RE.match(suffix):
        raise EmbedderError(
            f"{_rel(ACTIVE_POINTER)} contains {suffix!r}, expected a date like "
            "2026_12_13. Run: python scripts/build_index.py"
        )
    return f"{COLLECTION_PREFIX}{suffix}"


# --------------------------------------------------------------------------
# clients and collections
# --------------------------------------------------------------------------


@lru_cache(maxsize=1)
def get_client() -> chromadb.ClientAPI:
    """Persistent Chroma client. Telemetry is off: the demo must not phone home."""
    ensure_dirs()
    return chromadb.PersistentClient(
        path=str(CHROMA_DIR),
        settings=ChromaSettings(anonymized_telemetry=False, allow_reset=False),
    )


def get_collection(name: str | None = None):
    """Open the active (or named) collection for querying."""
    client = get_client()
    target = name or active_collection_name()
    try:
        return client.get_collection(target, embedding_function=None)
    except Exception as exc:
        raise EmbedderError(
            f"collection {target!r} could not be opened: {exc}. "
            "Run: python scripts/build_index.py"
        ) from exc


# --------------------------------------------------------------------------
# chunks
# --------------------------------------------------------------------------


def read_chunks(chunks_path: Path | str = CHUNKS_PATH) -> list[dict]:
    """Read and validate ``chunks.jsonl`` before it reaches the vector store."""
    path = Path(chunks_path)
    if not path.exists():
        raise EmbedderError(
            f"missing {_rel(path)}. Run: python -m src.chunker "
            "(then python scripts/build_index.py)"
        )

    rows: list[dict] = []
    seen_ids: set[str] = set()
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise EmbedderError(
                f"{_rel(path)}:{number} is not valid JSON: {exc}. "
                "Fix the line or re-run: python -m src.chunker"
            ) from exc
        missing = [key for key in REQUIRED_CHUNK_KEYS if not row.get(key)]
        if missing:
            raise EmbedderError(
                f"{_rel(path)}:{number} is missing {missing}; re-run "
                "python -m src.chunker"
            )
        if row["chunk_id"] in seen_ids:
            raise EmbedderError(
                f"duplicate chunk_id {row['chunk_id']!r} in {_rel(path)}"
            )
        seen_ids.add(row["chunk_id"])
        rows.append(row)

    if not rows:
        raise EmbedderError(f"{_rel(path)} contains no chunks; chunking produced nothing")
    return rows


def _single_chunker_version(chunks: list[dict]) -> str:
    versions = {chunk["chunker_version"] for chunk in chunks}
    if len(versions) != 1:
        raise EmbedderError(
            f"chunks.jsonl mixes chunker versions {sorted(versions)}; rebuild the "
            "corpus from one chunker run"
        )
    return versions.pop()


def _read_manifest() -> dict:
    if not MANIFEST_PATH.exists():
        raise EmbedderError(
            f"missing {_rel(MANIFEST_PATH)}. Run: python -m src.loader"
        )
    try:
        return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise EmbedderError(f"{_rel(MANIFEST_PATH)} is not valid JSON: {exc}") from exc


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------


def _row_metadata(chunk: dict) -> dict[str, str]:
    metadata = {key: str(chunk[key]) for key in CHROMA_METADATA_KEYS}
    for key, value in metadata.items():
        if not value.strip():
            raise EmbedderError(
                f"{chunk['chunk_id']} has an empty {key!r}; Chroma metadata must "
                "be non-empty scalars"
            )
    return metadata


def _collection_matches(
    collection, *, chunk_count: int, chunker_version: str, corpus_version: str,
    embedding_model: str, expected_documents: dict[str, str],
) -> bool:
    meta = collection.metadata or {}
    if collection.count() != chunk_count:
        return False
    if meta.get("chunk_count") != chunk_count:
        return False
    if meta.get("chunker_version") != chunker_version:
        return False
    if meta.get("corpus_version") != corpus_version:
        return False
    if meta.get("embedding_model") != embedding_model:
        return False
    stored = collection.get(include=["documents"])
    return dict(zip(stored["ids"], stored["documents"])) == expected_documents


def build_index(
    chunks_path: Path | str = CHUNKS_PATH, collection: str | None = None
) -> IndexInfo:
    """Build (or reuse) the Chroma collection for the current chunks file.

    Writes ``chroma/ACTIVE`` only after the collection is complete and its
    count has been verified, so a crash mid-build cannot point the app at a
    partial index.
    """
    ensure_dirs()
    manifest = _read_manifest()
    corpus_version = str(manifest.get("corpus_version") or "")
    name = collection or collection_name(corpus_version)

    chunks = read_chunks(chunks_path)
    chunker_version = _single_chunker_version(chunks)
    model_id = settings.embedding_model
    expected_documents = {chunk["chunk_id"]: chunk["text"] for chunk in chunks}

    client = get_client()

    existing_names = {col.name for col in client.list_collections()}
    if name in existing_names:
        existing = client.get_collection(name, embedding_function=None)
        if _collection_matches(
            existing,
            chunk_count=len(chunks),
            chunker_version=chunker_version,
            corpus_version=corpus_version,
            embedding_model=model_id,
            expected_documents=expected_documents,
        ):
            _write_active(name)
            return IndexInfo(
                name=name,
                chunk_count=len(chunks),
                embedding_model=model_id,
                chunker_version=chunker_version,
                corpus_version=corpus_version,
                built_at=str(existing.metadata.get("built_at", "")),
            )
        # Stale index for the same corpus version: replace it. A different
        # corpus version would have a different name and would be left alone.
        client.delete_collection(name)

    built_at = _iso(datetime.now(timezone.utc))
    target = client.create_collection(
        name=name,
        configuration={"hnsw": {"space": "cosine"}},
        metadata={
            "embedding_model": model_id,
            "chunker_version": chunker_version,
            "corpus_version": corpus_version,
            "built_at": built_at,
            "chunk_count": len(chunks),
        },
        embedding_function=None,
    )

    for start in range(0, len(chunks), BATCH_SIZE):
        batch = chunks[start : start + BATCH_SIZE]
        target.add(
            ids=[chunk["chunk_id"] for chunk in batch],
            documents=[chunk["text"] for chunk in batch],
            embeddings=embed_texts([chunk["text"] for chunk in batch]),
            metadatas=[_row_metadata(chunk) for chunk in batch],
        )

    if target.count() != len(chunks):
        raise EmbedderError(
            f"collection {name!r} has {target.count()} rows after insert, "
            f"expected {len(chunks)}. The index is partial — do not use it."
        )

    _write_active(name)
    return IndexInfo(
        name=name,
        chunk_count=len(chunks),
        embedding_model=model_id,
        chunker_version=chunker_version,
        corpus_version=corpus_version,
        built_at=built_at,
    )


# --------------------------------------------------------------------------
# startup guard
# --------------------------------------------------------------------------


def assert_index_matches_manifest(chunks_path: Path | str = CHUNKS_PATH) -> IndexInfo:
    """Fail fast when the active index and the corpus disagree.

    App-facing (Phase 6): an index built from yesterday's chunks is worse than
    no index, because every answer still *looks* cited.
    """
    manifest = _read_manifest()
    corpus_version = str(manifest.get("corpus_version") or "")
    chunks = read_chunks(chunks_path)
    chunker_version = _single_chunker_version(chunks)
    expected_documents = {chunk["chunk_id"]: chunk["text"] for chunk in chunks}

    name = active_collection_name()
    collection = get_collection(name)
    meta = collection.metadata or {}

    problems: list[str] = []
    expected_name = collection_name(corpus_version)
    if name != expected_name:
        problems.append(
            f"active collection is {name!r} but corpus version maps to {expected_name!r}"
        )
    if collection.count() != len(chunks):
        problems.append(
            f"collection has {collection.count()} rows, chunks.jsonl has {len(chunks)}"
        )
    if meta.get("chunk_count") != len(chunks):
        problems.append(
            f"collection metadata chunk_count={meta.get('chunk_count')!r} "
            f"but chunks.jsonl has {len(chunks)}"
        )
    if meta.get("chunker_version") != chunker_version:
        problems.append(
            f"chunker_version {meta.get('chunker_version')!r} != {chunker_version!r}"
        )
    if meta.get("corpus_version") != corpus_version:
        problems.append(
            f"corpus_version {meta.get('corpus_version')!r} != {corpus_version!r}"
        )
    if meta.get("embedding_model") != settings.embedding_model:
        problems.append(
            f"embedding_model {meta.get('embedding_model')!r} != "
            f"{settings.embedding_model!r}"
        )
    stored = collection.get(include=["documents"])
    stored_documents = dict(zip(stored["ids"], stored["documents"]))
    if set(stored_documents) != set(expected_documents):
        missing = len(set(expected_documents) - set(stored_documents))
        extra = len(set(stored_documents) - set(expected_documents))
        problems.append(
            f"chunk ids differ ({missing} missing, {extra} unexpected); "
            "chunks.jsonl was edited after the last embed"
        )
    elif stored_documents != expected_documents:
        changed = [cid for cid, text in expected_documents.items() if stored_documents[cid] != text]
        problems.append(
            f"chunk text differs from the indexed documents ({len(changed)} chunk(s), "
            f"e.g. {changed[0]!r}); chunks.jsonl was edited after the last embed"
        )

    if problems:
        raise EmbedderError(
            "index is stale relative to the corpus:\n  - "
            + "\n  - ".join(problems)
            + "\nRun: python scripts/build_index.py"
        )

    return IndexInfo(
        name=name,
        chunk_count=len(chunks),
        embedding_model=str(meta.get("embedding_model")),
        chunker_version=chunker_version,
        corpus_version=corpus_version,
        built_at=str(meta.get("built_at")),
    )


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


def _iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _rel(path: Path) -> str:
    try:
        return Path(path).resolve().relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return str(path)


def _write_active(name: str) -> None:
    if not name.startswith(COLLECTION_PREFIX):
        raise EmbedderError(
            f"collection name {name!r} does not start with {COLLECTION_PREFIX!r}"
        )
    suffix = name[len(COLLECTION_PREFIX) :]
    if not _COLLECTION_DATE_RE.match(suffix):
        raise EmbedderError(
            f"collection name {name!r} does not end in a date suffix "
            "(expected e.g. mf_faq_2026_12_13)"
        )
    ensure_dirs()
    tmp = ACTIVE_POINTER.with_suffix(".tmp")
    tmp.write_text(suffix + "\n", encoding="utf-8")
    tmp.replace(ACTIVE_POINTER)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    import argparse

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="Stage 3 — embed chunks into Chroma.")
    parser.add_argument(
        "--verify",
        action="store_true",
        help="only check that the active index matches the corpus",
    )
    args = parser.parse_args(argv)

    if args.verify:
        info = assert_index_matches_manifest()
    else:
        info = build_index()

    print(f"collection     : {info.name}")
    print(f"chunks         : {info.chunk_count}")
    print(f"embedding_model: {info.embedding_model}")
    print(f"chunker_version: {info.chunker_version}")
    print(f"corpus_version : {info.corpus_version}")
    print(f"built_at       : {info.built_at}")
    print(f"active pointer : {_rel(ACTIVE_POINTER)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
