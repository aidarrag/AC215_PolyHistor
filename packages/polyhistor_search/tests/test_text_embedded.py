"""CHROMA_MODE=embedded (polyhistor_search.text): the saved text vectors searched in memory, with no ChromaDB server
and no model. Hermetic: a 4-dimensional toy index in a temporary DATA_DIR and a fake encoder, so it runs in
`make test-api` and in CI."""

import json

import numpy as np
import pandas as pd
import pytest
from polyhistor_schema import SearchFilters


@pytest.fixture
def toy_index(tmp_path, monkeypatch):
    """A three-chunk, two-painting text index on disk, as index-text would have saved it."""
    data = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data))
    monkeypatch.setenv("DATA_VERSION", "toy")
    monkeypatch.setenv("CHROMA_MODE", "embedded")
    folder = data / "indexes" / "toy" / "text"
    folder.mkdir(parents=True)
    vectors = np.array([[1, 0, 0, 0], [0.9, 0.1, 0, 0], [0, 0, 1, 0]], dtype=np.float32)
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    pd.DataFrame(
        {
            "chunk_id": ["aic:1#0", "aic:1#1", "aic:2#0"],
            "text": ["A rainy boulevard", "Umbrellas on the pavement", "A quiet landscape"],
            "metadata": [
                json.dumps({"artwork_id": "aic:1", "chunk_index": 0, "date_start": 1877}),
                json.dumps({"artwork_id": "aic:1", "chunk_index": 1, "date_start": 1877}),
                json.dumps({"artwork_id": "aic:2", "chunk_index": 0, "date_start": 1665}),
            ],
        }
    ).to_parquet(folder / "chunks.parquet", index=False)
    np.save(folder / "embeddings.npy", vectors)
    (folder / "index_meta.json").write_text(
        json.dumps(
            {
                "status": "built",
                "collection": "artworks-toy",
                "chunks": 3,
                "embedding_dim": 4,
                "embedding_model": "toy-model",
                "embedding_revision": "rev1",
                "query_instruction": "q: ",
                "files": {"chunks": "chunks.parquet", "embeddings": "embeddings.npy"},
            }
        )
    )
    import importlib

    from polyhistor_search import text

    importlib.reload(text)  # CHROMA_MODE and the paths are read at import

    class FakeModel:
        def encode(self, s, normalize_embeddings=True):
            return (
                np.array([1, 0, 0, 0], dtype=np.float32)
                if "boulevard" in s
                else np.array([0, 0, 1, 0], dtype=np.float32)
            )

    text._model.cache_clear()
    text._collection.cache_clear()
    text._index_meta.cache_clear()
    monkeypatch.setattr(text, "_model", lambda: FakeModel())
    return text, folder


def test_embedded_mode_loads_the_saved_vectors_and_searches(toy_index):
    text, folder = toy_index
    collection = text._collection()
    assert collection.count() == 3
    hits = text.search_text("boulevard", top_k=5)
    assert [h.artwork_id for h in hits] == ["aic:1", "aic:2"], "one Candidate per painting, best first"
    assert hits[0].matched_text == "A rainy boulevard" and hits[0].found_by == ["text"]
    assert hits[0].score > hits[1].score


def test_embedded_mode_applies_date_filters(toy_index):
    text, _ = toy_index
    hits = text.search_text("boulevard", filters=SearchFilters(date_from=1800), top_k=5)
    assert [h.artwork_id for h in hits] == ["aic:1"]


def test_embedded_mode_answers_like_chroma_nearest_first_with_distances(toy_index):
    text, _ = toy_index
    import numpy as np

    hits = text._collection().query(query_embeddings=[np.array([1, 0, 0, 0], dtype="float32")], n_results=3)
    assert hits["ids"][0] == ["aic:1#0", "aic:1#1", "aic:2#0"]
    assert hits["distances"][0][0] == pytest.approx(0.0) and hits["distances"][0][-1] == pytest.approx(1.0)
    assert hits["metadatas"][0][0]["artwork_id"] == "aic:1"


def test_embedded_mode_loads_once(toy_index):
    text, _ = toy_index
    assert text._collection() is text._collection()


def test_embedded_mode_says_what_is_missing(toy_index):
    text, folder = toy_index
    (folder / "embeddings.npy").unlink()
    text._collection.cache_clear()
    with pytest.raises(RuntimeError, match="saved vectors"):
        text._collection()
