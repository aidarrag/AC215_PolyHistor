"""search_text's own logic (polyhistor_search.text), whichever index answers: what it sends to the model and to the
collection, and how it turns chunks into one Candidate per painting. Hermetic: the model and the collection are
stand-ins that record what they were asked, so nothing is loaded and no server is needed. The in-memory index
(CHROMA_MODE=embedded) has its own tests in test_text_embedded.py."""

import json

import numpy as np
import pytest
from polyhistor_schema import SearchFilters
from polyhistor_search import text

META = {
    "status": "built",
    "collection": "artworks-toy",
    "embedding_model": "toy-model",
    "embedding_revision": "rev1",
    "query_instruction": "Represent this sentence for searching relevant passages: ",
}

# chunk text, artwork_id, distance: nearest first, as Chroma answers. aic:1 has two chunks.
CHUNKS = [
    ("A rainy boulevard", "aic:1", 0.1),
    ("Umbrellas on the pavement", "aic:1", 0.2),
    ("A quiet landscape", "aic:2", 0.3),
    ("A harbour at dusk", "aic:3", 0.5),
    ("A still life with fruit", "aic:4", 0.7),
]


class FakeModel:
    def __init__(self):
        self.encoded = []

    def encode(self, sentence, normalize_embeddings=True):
        self.encoded.append(sentence)
        return np.array([1, 0, 0, 0], dtype="float32")


class FakeCollection:
    """Answers .query() in Chroma's format from the chunks it was given, and keeps what it was asked."""

    def __init__(self, chunks):
        self.chunks, self.asked = chunks, None

    def count(self):
        return len(self.chunks)

    def query(self, query_embeddings, n_results, where=None, include=None):
        self.asked = {"n_results": n_results, "where": where, "vector": query_embeddings[0]}
        rows = self.chunks[:n_results]
        return {
            "ids": [[f"{artwork_id}#{i}" for i, (_, artwork_id, _) in enumerate(rows)]],
            "documents": [[chunk for chunk, _, _ in rows]],
            "metadatas": [[{"artwork_id": a, "source_url": f"https://example.org/{a}"} for _, a, _ in rows]],
            "distances": [[distance for _, _, distance in rows]],
        }


@pytest.fixture
def stand_ins(monkeypatch):
    """search_text with a fake model and a fake collection of CHUNKS. Returns both, to see what they were asked."""
    model, collection = FakeModel(), FakeCollection(CHUNKS)
    monkeypatch.setattr(text, "_index_meta", lambda: META)
    monkeypatch.setattr(text, "_model", lambda: model)
    monkeypatch.setattr(text, "_collection", lambda: collection)
    return model, collection


@pytest.fixture
def no_cached_index():
    """For tests of the loaders themselves: the metadata and the collection load once per process, so start and
    finish with nothing kept. The real loaders are held here because a test may replace one of them by name."""
    loaders = (text._index_meta, text._collection)
    for loader in loaders:
        loader.cache_clear()
    yield
    for loader in loaders:
        loader.cache_clear()


# --- what search_text sends ---


def test_the_query_instruction_goes_in_front_of_the_query(stand_ins):
    model, collection = stand_ins
    text.search_text("a rainy street")
    assert model.encoded == ["Represent this sentence for searching relevant passages: a rainy street"]
    assert collection.asked["vector"] == [1.0, 0.0, 0.0, 0.0], "the query's vector is what the collection searches"


def test_it_asks_for_three_chunks_per_painting_wanted(stand_ins):
    _, collection = stand_ins
    text.search_text("a rainy street", top_k=2)
    assert collection.asked["n_results"] == 6


def test_the_date_filter_is_passed_to_the_collection(stand_ins):
    _, collection = stand_ins
    text.search_text("a rainy street", filters=SearchFilters(date_from=1800, date_to=1899))
    assert collection.asked["where"] == {"$and": [{"date_start": {"$gte": 1800}}, {"date_start": {"$lte": 1899}}]}
    text.search_text("a rainy street")
    assert collection.asked["where"] is None


@pytest.mark.parametrize(
    ("filters", "where"),
    [
        (None, None),
        (SearchFilters(), None),
        (SearchFilters(date_from=1800), {"date_start": {"$gte": 1800}}),
        (SearchFilters(date_to=1899), {"date_start": {"$lte": 1899}}),
        (
            SearchFilters(date_from=1800, date_to=1899),
            {"$and": [{"date_start": {"$gte": 1800}}, {"date_start": {"$lte": 1899}}]},
        ),
    ],
)
def test_filters_become_chromas_where_syntax(filters, where):
    assert text._where(filters) == where


# --- what search_text returns ---


def test_each_painting_appears_once_with_its_best_chunk(stand_ins):
    results = text.search_text("a rainy street", top_k=10)
    assert [c.artwork_id for c in results] == ["aic:1", "aic:2", "aic:3", "aic:4"]
    best = results[0]
    assert best.matched_text == "A rainy boulevard", "the nearer of aic:1's two chunks"
    assert best.score == pytest.approx(0.9), "score is 1 - cosine distance"
    assert best.found_by == ["text"]
    assert best.source_url == "https://example.org/aic:1"


def test_it_stops_at_top_k_paintings(stand_ins):
    results = text.search_text("a rainy street", top_k=2)
    assert [c.artwork_id for c in results] == ["aic:1", "aic:2"]


def test_no_matching_chunks_is_an_empty_list(monkeypatch, stand_ins):
    monkeypatch.setattr(text, "_collection", lambda: FakeCollection([]))
    assert text.search_text("a rainy street", filters=SearchFilters(date_from=2000)) == []


# --- the in-memory index's filters (SavedVectors) ---


@pytest.fixture
def saved():
    """Three chunks in memory: two dated paintings and one without a date, all equally near the query."""
    metadatas = [{"artwork_id": "aic:1", "date_start": 1877}, {"artwork_id": "aic:2", "date_start": 1665}, {}]
    vectors = np.array([[1, 0], [1, 0], [1, 0]], dtype="float32")
    return text.SavedVectors("artworks-toy", ["aic:1#0", "aic:2#0", "aic:3#0"], ["a", "b", "c"], metadatas, vectors)


@pytest.mark.parametrize(
    ("where", "expected"),
    [
        (None, {"aic:1#0", "aic:2#0", "aic:3#0"}),
        ({"date_start": {"$gte": 1800}}, {"aic:1#0"}),
        ({"date_start": {"$lte": 1700}}, {"aic:2#0"}),
        ({"$and": [{"date_start": {"$gte": 1600}}, {"date_start": {"$lte": 1900}}]}, {"aic:1#0", "aic:2#0"}),
        ({"$and": [{"date_start": {"$gte": 1700}}, {"date_start": {"$lte": 1800}}]}, set()),
    ],
)
def test_saved_vectors_apply_the_filters_search_text_sends(saved, where, expected):
    hits = saved.query(query_embeddings=[[1, 0]], n_results=3, where=where)
    assert set(hits["ids"][0]) == expected, "a chunk without a date fails every date condition, as in Chroma"


@pytest.mark.parametrize(
    ("where", "message"),
    [
        ({"artist": {"$eq": "Monet"}}, "unsupported filter field 'artist'"),
        ({"date_start": {"$gt": 1800}}, r"unsupported operator '\$gt'"),
    ],
)
def test_saved_vectors_refuse_a_filter_they_do_not_implement(saved, where, message):
    with pytest.raises(ValueError, match=message):
        saved.query(query_embeddings=[[1, 0]], n_results=3, where=where)


# --- loading ---


@pytest.mark.parametrize("meta", [None, {"status": "placeholder"}])
def test_it_says_when_no_text_index_is_built(tmp_path, monkeypatch, no_cached_index, meta):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATA_VERSION", "toy")
    if meta is not None:
        folder = tmp_path / "indexes" / "toy" / "text"
        folder.mkdir(parents=True)
        (folder / "index_meta.json").write_text(json.dumps(meta))
    with pytest.raises(RuntimeError, match="No text index built for toy"):
        text._index_meta()


def test_http_mode_asks_the_chroma_server_for_the_collection_named_in_the_metadata(monkeypatch, no_cached_index):
    asked = {}

    class FakeClient:
        def __init__(self, host, port, settings=None):
            asked.update(host=host, port=port)

        def get_collection(self, name):
            asked["collection"] = name
            return FakeCollection(CHUNKS)

    monkeypatch.setattr(text, "_index_meta", lambda: META)
    monkeypatch.setattr(text, "CHROMA_MODE", "http")
    monkeypatch.setattr(text, "CHROMA_HOST", "chromadb")
    monkeypatch.setattr(text, "CHROMA_PORT", 8000)
    monkeypatch.setattr(text.chromadb, "HttpClient", FakeClient)
    assert text._collection().count() == len(CHUNKS)
    assert asked == {"host": "chromadb", "port": 8000, "collection": "artworks-toy"}


def test_an_unknown_chroma_mode_is_refused(monkeypatch, no_cached_index):
    monkeypatch.setattr(text, "_index_meta", lambda: META)
    monkeypatch.setattr(text, "CHROMA_MODE", "sqlite")
    with pytest.raises(RuntimeError, match='CHROMA_MODE=\'sqlite\': use "http" or "embedded"'):
        text._collection()


def test_warm_up_loads_the_model_and_the_collection(monkeypatch):
    loaded = []
    monkeypatch.setattr(text, "_model", lambda: loaded.append("model"))
    monkeypatch.setattr(text, "_collection", lambda: loaded.append("collection"))
    text.warm_up()
    assert loaded == ["model", "collection"]
