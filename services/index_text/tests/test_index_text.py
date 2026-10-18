"""Index text: the document template, chunking, chunk metadata, and when saved vectors may be reused.
Run with `make test` (inside the index-text container). No model or ChromaDB is used."""

import json

import numpy as np

from polyhistor_schema import Artwork
from src.main import (
    CHUNKS_FILE, EMBEDDING_MODEL, EMBEDDING_REVISION, EMBEDDINGS_FILE, build_document, chunk, chunk_metadata,
    restorable, split_document,
)


def words(text: str) -> int:
    """A stand-in tokenizer for tests: one token per word."""
    return len(text.split())


ARTWORK = Artwork(artwork_id="aic:20684", title="Paris Street; Rainy Day", artist="Gustave Caillebotte",
                  date_display="1877", date_start=1877, medium="Oil on canvas", subjects=["rain", "umbrellas"],
                  description="A busy intersection in Paris.", source_url="https://www.artic.edu/artworks/20684",
                  dataset_version="data-v1")


def test_build_document_template():
    assert build_document(ARTWORK) == ("Paris Street; Rainy Day. Gustave Caillebotte, 1877. Oil on canvas.\n"
                                       "Subjects: rain, umbrellas.\n"
                                       "A busy intersection in Paris.")


def test_short_document_stays_whole():
    text = build_document(ARTWORK)
    assert split_document(text, words, max_tokens=100) == [text]


def test_long_document_splits_at_sentences_with_header_and_overlap():
    header = "Title. Artist, 1900."
    body = " ".join(f"Sentence number {i} is here." for i in range(12))  # 5 words each
    pieces = split_document(header + "\n" + body, words, max_tokens=20)
    assert len(pieces) > 1
    for p in pieces:
        assert p.startswith(header + "\n")  # every chunk still names the painting
        assert words(p) <= 20  # and none goes over the limit
    last_of_first = pieces[0].rsplit("Sentence", 1)[1]
    assert "Sentence" + last_of_first in pieces[1]  # one sentence of overlap


def test_chunk_ids_and_metadata():
    chunks = chunk(ARTWORK, build_document(ARTWORK), words)
    assert [c.chunk_id for c in chunks] == ["aic:20684#0"]
    meta = chunk_metadata(chunks[0])
    assert meta["artwork_id"] == "aic:20684" and meta["date_start"] == 1877


def test_chunk_metadata_drops_unknown_values():
    """Chroma rejects None, and some paintings have no start year."""
    undated = ARTWORK.model_copy(update={"date_start": None})
    meta = chunk_metadata(chunk(undated, build_document(undated), words)[0])
    assert "date_start" not in meta


def _saved_index(tmp_path, monkeypatch, catalog_sha="abc"):
    """A temporary data folder holding a manifest and saved vectors for DATA_VERSION=test."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATA_VERSION", "test")
    (tmp_path / "processed" / "test").mkdir(parents=True)
    (tmp_path / "processed" / "test" / "manifest.json").write_text(json.dumps({"catalog_sha256": catalog_sha}))
    folder = tmp_path / "indexes" / "test" / "text"
    folder.mkdir(parents=True)
    (folder / CHUNKS_FILE).write_bytes(b"x")
    np.save(folder / EMBEDDINGS_FILE, np.zeros((1, 2), np.float32))
    return {"files": {"chunks": CHUNKS_FILE, "embeddings": EMBEDDINGS_FILE}, "embedding_model": EMBEDDING_MODEL,
            "embedding_revision": EMBEDDING_REVISION, "catalog_sha256": "abc"}


def test_saved_vectors_are_reused_when_everything_matches(tmp_path, monkeypatch):
    assert restorable(_saved_index(tmp_path, monkeypatch)) is None


def test_saved_vectors_are_not_reused_for_another_model_or_catalog(tmp_path, monkeypatch):
    meta = _saved_index(tmp_path, monkeypatch)
    assert "saved vectors are from" in restorable({**meta, "embedding_revision": "older"})
    assert restorable({**meta, "catalog_sha256": "different"}) == "saved vectors are from another catalog"


def test_old_index_without_saved_vectors_is_rebuilt(tmp_path, monkeypatch):
    meta = _saved_index(tmp_path, monkeypatch)
    assert restorable({k: v for k, v in meta.items() if k != "files"}) == "no saved vectors"
