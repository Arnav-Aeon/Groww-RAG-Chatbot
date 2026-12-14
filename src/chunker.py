"""Phase 2 — Chunking stage.

Turns each Phase 1 fact sheet into one chunk per citable fact, with the metadata
Chroma needs later (``scheme``, ``field``, ``source_url``, ``fetched_at``).

Design rules taken from implementation.md Phase 2 / field_inventory.md:

* **No LLM.** Deterministic, label-driven parsing only. AC-11 depends on values
  being byte-identical to the loaded text, so nothing here rewrites a value.
* **One fact per chunk.** Text is ``"<Scheme> — <Label>: <Value>"``; the scheme
  prefix exists purely to give the embedding scheme context.
* **Absent means absent.** A field the page does not state (e.g. lock-in on a
  non-ELSS fund) emits nothing at all — never "Not applicable", which would
  become citable as fact.
* **Deterministic output.** Rows are ordered by page, then by the closed field
  vocabulary, so ``chunks.jsonl`` diffs are stable across runs.
* **Low yield is loud.** A page producing fewer than three chunks aborts the
  build; that almost always means the Phase 1 parser regressed.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path

from src.config import CHUNKS_PATH, PROJECT_ROOT
from src.constants import FIELD_VOCABULARY
from src.loader import Document, iter_documents

CHUNKER_VERSION = "v1"
AMC_DOC_ID = "hdfc_amc_overview"
MAX_TOKENS = 120
MIN_CHUNKS_PER_PAGE = 3
#: The AMC page is deliberately a single overview chunk (implementation.md
#: Phase 2 task 4; field_inventory §5.4 drops its scheme cards), so the
#: regression guard is one chunk there instead of three.
MIN_CHUNKS_BY_DOC = {AMC_DOC_ID: 1}

#: MiniLM-L6-v2 uses the bert-base-uncased WordPiece vocabulary; this cache file
#: is that tokenizer, so counts match what the embedding model will actually see.
TOKENIZER_CACHE = PROJECT_ROOT / ".cache" / "all-MiniLM-L6-v2.tokenizer.json"

HEADER_KEYS = {"source url", "fetched at", "extractor", "scheme", "amc", "category"}

#: Page label -> closed vocabulary (architecture §5.2). Longest/most specific
#: labels first; matching is exact on the normalised label.
LABEL_TO_FIELD: dict[str, str] = {
    "expense ratio": "expense_ratio",
    "base expense ratio": "expense_ratio",
    "exit load": "exit_load",
    "min. sip": "min_sip",
    "min sip": "min_sip",
    "minimum sip": "min_sip",
    "min. additional": "min_sip",
    "min. for 1st investment": "min_investment",
    "minimum investment": "min_investment",
    "lock-in": "lock_in",
    "lock in": "lock_in",
    "lock in period": "lock_in",
    "riskometer": "riskometer",
    "risk": "riskometer",
    "benchmark": "benchmark",
    "benchmark index name": "benchmark",
    "fund manager": "fund_manager",
    "nav": "nav",
    "aum": "aum",
    "amc total aum": "aum",
    "launch date": "launch_date",
    "statement download": "statement_download",
    "fund category": "other",
    "amc name": "amc_overview",
    "amc incorporation date": "amc_overview",
    "amc chief executive officer": "amc_overview",
}

SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


class ChunkerError(RuntimeError):
    """Raised when chunking would produce a corpus we cannot trust."""


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    doc_id: str
    amc: str
    scheme: str
    category: str
    field: str
    text: str
    source_url: str
    fetched_at: str
    tokens: int
    chunker_version: str

    def to_row(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------------
# token counting
# --------------------------------------------------------------------------


@lru_cache(maxsize=1)
def get_tokenizer():
    """The MiniLM tokenizer if the cached file is present, else ``None``."""
    if not TOKENIZER_CACHE.exists():
        return None
    try:
        from tokenizers import Tokenizer
    except ImportError:
        return None
    try:
        return Tokenizer.from_file(str(TOKENIZER_CACHE))
    except Exception:
        return None


def tokenizer_name() -> str:
    return "MiniLM/bert-wordpiece" if get_tokenizer() else "heuristic"


def count_tokens(text: str) -> int:
    """Token count with the real tokenizer, or a conservative estimate.

    The estimate counts word and punctuation units separately (BERT splits
    numbers digit-by-digit) and adds two for ``[CLS]``/``[SEP]``, so it errs
    toward over-counting rather than under-counting the cap.
    """
    tokenizer = get_tokenizer()
    if tokenizer is not None:
        return len(tokenizer.encode(text).ids)
    units = re.findall(r"\w+|[^\w\s]", text)
    return len(units) + 2


# --------------------------------------------------------------------------
# parsing
# --------------------------------------------------------------------------


def parse_document_text(text: str) -> tuple[dict[str, str], list[tuple[str, str]], str]:
    """Split a fact sheet into (header, facts, description).

    ``facts`` preserves page order — several fields legitimately appear twice
    (``Expense ratio`` / ``Base expense ratio``, ``Benchmark`` / ``Benchmark
    index name``) and both must survive as separate chunks.
    """
    header: dict[str, str] = {}
    facts: list[tuple[str, str]] = []
    description_lines: list[str] = []
    in_description = False

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.lower().startswith("about the fund:"):
            in_description = True
            rest = line.split(":", 1)[1].strip()
            if rest:
                description_lines.append(rest)
            continue
        if in_description:
            description_lines.append(line)
            continue
        if ":" not in line:
            continue
        label, value = line.split(":", 1)
        label = label.strip()
        value = value.strip()
        if label.lower() in HEADER_KEYS:
            header[label.lower()] = value
        else:
            facts.append((label, value))

    return header, facts, " ".join(description_lines).strip()


def label_to_field(label: str) -> str:
    field = LABEL_TO_FIELD.get(label.strip().lower())
    if field is None:
        return "other"
    if field not in FIELD_VOCABULARY:  # pragma: no cover - guards a typo in the map
        raise ChunkerError(f"label {label!r} maps to unknown field {field!r}")
    return field


def first_sentences(text: str, count: int = 2) -> str:
    sentences = [s.strip() for s in SENTENCE_SPLIT.split(text) if s.strip()]
    return " ".join(sentences[:count])


# --------------------------------------------------------------------------
# splitting
# --------------------------------------------------------------------------


def _pack(pieces: list[str], limit: int) -> list[str]:
    out: list[str] = []
    current = ""
    for piece in pieces:
        candidate = f"{current} {piece}".strip() if current else piece
        if current and count_tokens(candidate) > limit:
            out.append(current)
            current = piece
        else:
            current = candidate
    if current:
        out.append(current)
    return out


def split_to_limit(text: str, limit: int = MAX_TOKENS) -> list[str]:
    """Split on clause boundaries so a number never separates from its unit.

    Sentence first, then ``;``, then ``,``. A single clause that still exceeds
    the limit is kept intact — over-cap is preferable to a dangling ``%``.
    """
    if count_tokens(text) <= limit:
        return [text]

    for separator in (SENTENCE_SPLIT, re.compile(r";\s+"), re.compile(r",\s+")):
        pieces = [p.strip() for p in separator.split(text) if p.strip()]
        if len(pieces) > 1:
            packed = _pack(pieces, limit)
            if all(count_tokens(p) <= limit for p in packed):
                return packed

    return [text]


# --------------------------------------------------------------------------
# chunk building
# --------------------------------------------------------------------------


def _fact_chunks(doc: Document, category: str, fetched_at: str) -> list[tuple[str, str]]:
    """Return (field, text) pairs, unsorted and without ids."""
    _header, facts, description = parse_document_text(doc.text)
    pieces: list[tuple[str, str]] = []

    if doc.doc_id == AMC_DOC_ID:
        # One AMC-level chunk: the page's scheme cards were already dropped by
        # the loader (field_inventory §5.4), so this is the whole record.
        combined = "; ".join(f"{label}: {value}" for label, value in facts)
        if not combined:
            raise ChunkerError(f"[{doc.doc_id}] no AMC facts found in loaded text")
        for part in split_to_limit(f"{doc.scheme} — AMC overview: {combined}"):
            pieces.append(("amc_overview", part))
        return pieces

    for label, value in facts:
        field = label_to_field(label)
        for part in split_to_limit(f"{doc.scheme} — {label}: {value}"):
            pieces.append((field, part))

    if description:
        blurb = first_sentences(description, 2)
        for part in split_to_limit(f"{doc.scheme} — About the fund: {blurb}"):
            pieces.append(("description", part))

    return pieces


def chunk_document(doc: Document, manifest_row: dict) -> list[Chunk]:
    """Build every chunk for one loaded page."""
    fetched_at = str(manifest_row.get("fetched_at", ""))[:10]
    if not fetched_at:
        raise ChunkerError(f"[{doc.doc_id}] manifest row has no fetched_at")

    category = str(manifest_row.get("category", ""))
    pieces = _fact_chunks(doc, category, fetched_at)

    order = {field: index for index, field in enumerate(FIELD_VOCABULARY)}
    # Stable sort: field vocabulary order first, page order preserved within a field.
    pieces.sort(key=lambda pair: order[pair[0]])

    counters: dict[str, int] = {}
    chunks: list[Chunk] = []
    for field, text in pieces:
        index = counters.get(field, 0)
        counters[field] = index + 1
        chunks.append(
            Chunk(
                chunk_id=f"{doc.doc_id}::{field}::{index}",
                doc_id=doc.doc_id,
                amc=doc.amc,
                scheme=doc.scheme,
                category=category,
                field=field,
                text=text,
                source_url=doc.url,
                fetched_at=fetched_at,
                tokens=count_tokens(text),
                chunker_version=CHUNKER_VERSION,
            )
        )
    return chunks


def _assert_unique_ids(chunks: list[Chunk]) -> None:
    seen: set[str] = set()
    for chunk in chunks:
        if chunk.chunk_id in seen:
            raise ChunkerError(f"duplicate chunk_id {chunk.chunk_id!r}")
        seen.add(chunk.chunk_id)


def chunk_all(chunks_path: Path | None = None) -> Path:
    """Chunk every loaded document and write ``Data/chunks.jsonl``."""
    target = chunks_path or CHUNKS_PATH
    from src.loader import load_all

    manifest = load_all(refresh=False)
    rows = {row["doc_id"]: row for row in manifest["pages"]}

    all_chunks: list[Chunk] = []
    for doc in iter_documents():
        chunks = chunk_document(doc, rows[doc.doc_id])
        minimum = MIN_CHUNKS_BY_DOC.get(doc.doc_id, MIN_CHUNKS_PER_PAGE)
        if len(chunks) < minimum:
            raise ChunkerError(
                f"[{doc.doc_id}] produced only {len(chunks)} chunk(s) "
                f"(minimum {minimum}). The loaded text is probably "
                f"incomplete — re-run: python -m src.loader"
            )
        all_chunks.extend(chunks)

    _assert_unique_ids(all_chunks)

    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".jsonl.tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as handle:
        for chunk in all_chunks:
            handle.write(json.dumps(chunk.to_row(), ensure_ascii=False) + "\n")
    tmp.replace(target)
    return target


def main(argv: list[str] | None = None) -> int:
    import argparse

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="Stage 2 — chunk corpus into facts.")
    parser.add_argument(
        "--out", default=None, help="override output path (default Data/chunks.jsonl)"
    )
    args = parser.parse_args(argv)

    target = chunk_all(Path(args.out) if args.out else None)

    rows = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]
    by_doc: dict[str, list[dict]] = {}
    for row in rows:
        by_doc.setdefault(row["doc_id"], []).append(row)

    print(f"chunks         : {len(rows)}")
    print(f"tokenizer      : {tokenizer_name()}")
    print(f"chunker_version: {CHUNKER_VERSION}")
    print(f"written        : {target}\n")
    print(f"{'doc_id':<22}{'chunks':>7}  fields")
    for doc_id, doc_rows in by_doc.items():
        fields = sorted({r["field"] for r in doc_rows})
        print(f"{doc_id:<22}{len(doc_rows):>7}  {', '.join(fields)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
