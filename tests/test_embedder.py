"""Phase 3 evidence — embedding stage (PRD AC-3).

Proves the collection is complete, versioned, correctly scoped (cosine), and
that the startup guard actually catches a corpus/index drift rather than merely
being importable.
"""

from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path

import numpy as np
import pytest

from src import config, embedder
from src.embedder import (
    CHROMA_METADATA_KEYS,
    VECTOR_DIM,
    EmbedderError,
    IndexInfo,
    active_collection_name,
    assert_index_matches_manifest,
    build_index,
    collection_name,
    embed_texts,
    get_collection,
    read_chunks,
    similarity_from_distance,
)

COLLECTION_RE = re.compile(r"^mf_faq_\d{4}_\d{2}_\d{2}$")


@pytest.fixture(scope="module")
def info() -> IndexInfo:
    # Builds on a cold checkout; reuses the collection when it already matches.
    return build_index()


@pytest.fixture(scope="module")
def chunks() -> list[dict]:
    return read_chunks(config.CHUNKS_PATH)


@pytest.fixture(scope="module")
def collection(info):
    return get_collection(info.name)


@pytest.fixture(scope="module")
def manifest() -> dict:
    return json.loads(config.MANIFEST_PATH.read_text(encoding="utf-8"))


# --- naming contract ------------------------------------------------------


def test_collection_name_is_date_based_and_stable(manifest, info):
    expected = collection_name(manifest["corpus_version"])
    assert expected == info.name
    assert COLLECTION_RE.match(info.name), info.name


def test_same_corpus_version_always_maps_to_the_same_name(manifest):
    name = collection_name(manifest["corpus_version"])
    assert collection_name(manifest["corpus_version"]) == name
    assert name == "mf_faq_" + manifest["corpus_version"][:10].replace("-", "_")


def test_bad_corpus_version_is_rejected():
    with pytest.raises(EmbedderError, match="not an ISO timestamp"):
        collection_name("13 Dec 2026")


def test_active_pointer_is_a_date_suffix(info):
    suffix = embedder.ACTIVE_POINTER.read_text(encoding="utf-8").strip()
    assert re.fullmatch(r"\d{4}_\d{2}_\d{2}", suffix), suffix
    assert active_collection_name() == info.name


# --- collection completeness and metadata (AC-3) -------------------------


def test_collection_count_equals_chunks_line_count(collection, chunks):
    assert collection.count() == len(chunks)


def test_collection_metadata_records_all_version_fields(collection, manifest, chunks):
    meta = collection.metadata
    assert meta is not None
    assert set(meta) >= {
        "embedding_model",
        "chunker_version",
        "corpus_version",
        "built_at",
        "chunk_count",
    }
    assert meta["embedding_model"] == config.settings.embedding_model
    assert meta["chunker_version"] == chunks[0]["chunker_version"]
    assert meta["corpus_version"] == manifest["corpus_version"]
    assert meta["chunk_count"] == len(chunks)
    assert re.match(r"^\d{4}-\d{2}-\d{2}T", meta["built_at"])


def test_every_chunk_is_present_with_its_text(collection, chunks):
    got = collection.get(include=["documents"])
    stored = dict(zip(got["ids"], got["documents"]))
    expected = {chunk["chunk_id"]: chunk["text"] for chunk in chunks}
    assert stored == expected


def test_row_metadata_is_flat_scalars_with_the_contract_keys(collection):
    got = collection.get(include=["metadatas"])
    for chunk_id, metadata in zip(got["ids"], got["metadatas"]):
        assert set(metadata) == set(CHROMA_METADATA_KEYS), chunk_id
        for key, value in metadata.items():
            assert isinstance(value, (str, int, float, bool)), (chunk_id, key)
            assert value not in (None, ""), (chunk_id, key)


def test_metadata_values_match_the_source_chunks(collection, chunks):
    by_id = {chunk["chunk_id"]: chunk for chunk in chunks}
    got = collection.get(include=["metadatas"])
    for chunk_id, metadata in zip(got["ids"], got["metadatas"]):
        for key in CHROMA_METADATA_KEYS:
            assert metadata[key] == str(by_id[chunk_id][key]), (chunk_id, key)


# --- vectors --------------------------------------------------------------


def test_vector_dimension_is_384(collection):
    got = collection.get(include=["embeddings"])
    assert len(got["embeddings"]) == collection.count()
    assert len(got["embeddings"][0]) == VECTOR_DIM


def test_embeddings_are_unit_normalised(collection):
    vectors = np.asarray(collection.get(include=["embeddings"])["embeddings"])
    norms = np.linalg.norm(vectors, axis=1)
    assert np.allclose(norms, 1.0, atol=1e-5), (norms.min(), norms.max())


def test_collection_uses_cosine_similarity(collection, chunks):
    """Query with a chunk's own vector: distance must be ~0, similarity ~1."""
    chunk = next(c for c in chunks if c["field"] == "expense_ratio")
    vector = embed_texts([chunk["text"]])[0]
    result = collection.query(query_embeddings=[vector], n_results=1)
    assert result["ids"][0][0] == chunk["chunk_id"]
    distance = float(result["distances"][0][0])
    assert distance < 1e-5
    assert similarity_from_distance(distance) == pytest.approx(1.0, abs=1e-5)


def test_similarity_conversion_is_one_minus_distance():
    assert similarity_from_distance(0.0) == 1.0
    assert similarity_from_distance(1.0) == 0.0
    assert similarity_from_distance(0.25) == 0.75


def test_embed_texts_returns_empty_for_empty_input():
    assert embed_texts([]) == []


# --- build behaviour ------------------------------------------------------


def test_rebuild_reuses_the_same_collection(manifest, chunks):
    first = build_index()
    second = build_index()
    assert first.name == second.name
    assert first.chunk_count == second.chunk_count == len(chunks)
    # Reuse, not rewrite: built_at is preserved when the index already matches.
    assert first.built_at == second.built_at


def test_build_rejects_a_missing_chunks_file(tmp_path):
    with pytest.raises(EmbedderError, match="missing"):
        build_index(tmp_path / "nope.jsonl")


def test_read_chunks_rejects_incomplete_rows(tmp_path):
    path = tmp_path / "bad.jsonl"
    path.write_text(json.dumps({"chunk_id": "x::y::0"}) + "\n", encoding="utf-8")
    with pytest.raises(EmbedderError, match="missing"):
        read_chunks(path)


def test_get_collection_rejects_unknown_name():
    with pytest.raises(EmbedderError, match="could not be opened"):
        get_collection("mf_faq_1999_01_01")


# --- startup guard --------------------------------------------------------


def test_guard_passes_on_a_fresh_index(info):
    checked = assert_index_matches_manifest()
    assert checked.name == info.name
    assert checked.chunk_count == info.chunk_count


def test_guard_fails_when_chunks_are_edited_without_reembedding(tmp_path, chunks):
    """Exit criterion: append a dummy line, then the guard must refuse."""
    edited = tmp_path / "chunks_edited.jsonl"
    dummy = dict(chunks[0], chunk_id="hdfc_elss::other::999", text="dummy fact: 1%")
    edited.write_text(
        "\n".join(json.dumps(row) for row in [*chunks, dummy]) + "\n",
        encoding="utf-8",
    )
    with pytest.raises(EmbedderError, match="index is stale"):
        assert_index_matches_manifest(edited)


def test_guard_fails_when_chunk_text_changes_without_reembedding(tmp_path, chunks):
    """Same ids and count are not enough: the indexed text must match too."""
    edited = tmp_path / "chunks_text_edited.jsonl"
    rows = [dict(chunk) for chunk in chunks]
    rows[0]["text"] = rows[0]["text"] + " (edited)"
    edited.write_text(
        "\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8"
    )
    with pytest.raises(EmbedderError, match="chunk text differs"):
        assert_index_matches_manifest(edited)


def test_guard_fails_when_active_pointer_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(embedder, "ACTIVE_POINTER", tmp_path / "ACTIVE")
    with pytest.raises(EmbedderError, match="no active index"):
        assert_index_matches_manifest()


def test_guard_fails_when_embedding_model_changes(monkeypatch):
    other = dataclasses.replace(config.settings, embedding_model="other/model")
    monkeypatch.setattr(embedder, "settings", other)
    with pytest.raises(EmbedderError, match="embedding_model"):
        assert_index_matches_manifest()


# --- artefact contract ----------------------------------------------------


def test_index_info_has_the_documented_contract(info):
    assert set(info.to_row()) == {
        "name",
        "chunk_count",
        "embedding_model",
        "chunker_version",
        "corpus_version",
        "built_at",
    }
    assert info.chunk_count == 58


def test_chroma_directory_is_gitignored():
    gitignore = (config.PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "chroma/" in gitignore
