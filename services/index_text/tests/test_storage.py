"""Index text: saving the vectors, loading them into ChromaDB, and deciding whether a rerun skips, restores or rebuilds.
A small in-memory stand-in replaces the ChromaDB server and the files go to a temporary folder: no model, no server."""

import json

import numpy as np
import pytest
import src.main as m
from chromadb.errors import InvalidCollectionException
from polyhistor_schema import Artwork


class FakeCollection:
    def __init__(self, name, metadata=None, wrong_count=False):
        self.name, self.metadata, self.wrong_count = name, metadata, wrong_count
        self.rows, self.add_calls = {}, 0

    def add(self, ids, embeddings, documents, metadatas):
        self.add_calls += 1
        for i, e, d, md in zip(ids, embeddings, documents, metadatas, strict=True):
            self.rows[i] = {"embedding": e, "document": d, "metadata": md}

    def count(self):
        return len(self.rows) + (1 if self.wrong_count else 0)


class FakeChroma:
    """The calls index-text makes on a ChromaDB client, kept in memory."""

    def __init__(self, wrong_count=False):
        self.collections, self.wrong_count = {}, wrong_count

    def heartbeat(self):
        return 1

    def list_collections(self):
        return list(self.collections.values())

    def delete_collection(self, name):
        del self.collections[name]

    def create_collection(self, name, metadata=None):
        self.collections[name] = FakeCollection(name, metadata, self.wrong_count)
        return self.collections[name]

    def get_collection(self, name):
        if name not in self.collections:
            raise InvalidCollectionException(f"Collection {name} does not exist.")
        return self.collections[name]


def words(text: str) -> int:
    return len(text.split())


def artwork(n: int, date_start: int | None = 1877) -> Artwork:
    return Artwork(
        artwork_id=f"aic:{n}",
        title=f"Painting {n}",
        artist="Gustave Caillebotte",
        date_start=date_start,
        source_url=f"https://www.artic.edu/artworks/{n}",
        dataset_version="test",
    )


@pytest.fixture
def data(tmp_path, monkeypatch):
    """DATA_VERSION=test in a temporary data folder, and a fake ChromaDB in place of the server."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATA_VERSION", "test")
    chroma = FakeChroma()
    monkeypatch.setattr(m, "connect", lambda: chroma)
    return chroma


def saved(dim=4):
    """Three chunks saved as files (one painting without a date), and the index_meta.json entries restore() reads."""
    chunks = [c for a in [artwork(1), artwork(2), artwork(3, None)] for c in m.chunk(a, m.build_document(a), words)]
    vectors = np.random.default_rng(0).random((len(chunks), dim)).astype(np.float32)
    m.save_vectors(chunks, vectors)
    meta = {"files": {"chunks": m.CHUNKS_FILE, "embeddings": m.EMBEDDINGS_FILE}, "chunks": len(chunks)}
    return chunks, vectors, {**meta, "embedding_dim": dim, "collection": m.COLLECTION}


def test_saved_vectors_restore_into_a_fresh_collection(data):
    chunks, vectors, meta = saved()
    m.restore(meta)
    rows = data.get_collection(m.COLLECTION).rows
    assert list(rows) == [c.chunk_id for c in chunks]
    assert np.allclose(rows["aic:1#0"]["embedding"], vectors[0])
    assert rows["aic:1#0"]["metadata"]["date_start"] == 1877
    assert "date_start" not in rows["aic:3#0"]["metadata"]  # still left out after the round trip through the files
    assert data.get_collection(m.COLLECTION).metadata["hnsw:space"] == "cosine"


def test_restore_stops_when_the_saved_files_disagree_with_index_meta(data):
    _, _, meta = saved()
    with pytest.raises(SystemExit, match="disagree"):
        m.restore({**meta, "chunks": 99})


def test_store_replaces_an_old_collection_and_adds_in_batches(data, monkeypatch):
    monkeypatch.setattr(m, "ADD_BATCH", 2)
    data.create_collection(m.COLLECTION).add(["old#0"], [[0.0]], ["old"], [{}])
    ids = [f"aic:{i}#0" for i in range(5)]
    m.store(ids, ["text"] * 5, [{}] * 5, np.zeros((5, 3), np.float32))
    collection = data.get_collection(m.COLLECTION)
    assert sorted(collection.rows) == sorted(ids)  # the old collection's chunk is gone: never duplicates
    assert collection.add_calls == 3  # 5 chunks in batches of 2


def test_store_stops_when_chroma_holds_the_wrong_count(monkeypatch):
    monkeypatch.setattr(m, "connect", lambda: FakeChroma(wrong_count=True))
    with pytest.raises(SystemExit, match="expected 2"):
        m.store(["a#0", "b#0"], ["a", "b"], [{}, {}], np.zeros((2, 3), np.float32))


def test_built_meta_ignores_a_missing_or_placeholder_index(data):
    assert m.built_meta() is None
    meta_path = m.paths.index_dir("text") / "index_meta.json"
    meta_path.parent.mkdir(parents=True)
    meta_path.write_text(json.dumps({"status": "placeholder"}))
    assert m.built_meta() is None
    meta_path.write_text(json.dumps({"status": "built", "chunks": 3}))
    assert m.built_meta() == {"status": "built", "chunks": 3}


def test_collection_complete_only_when_it_holds_every_chunk(data):
    meta = {"collection": m.COLLECTION, "chunks": 2}
    assert not m.collection_complete(meta)  # no collection yet
    collection = data.create_collection(m.COLLECTION)
    collection.add(["a#0"], [[0.0]], ["a"], [{}])
    assert not m.collection_complete(meta)  # 1 of 2
    collection.add(["b#0"], [[0.0]], ["b"], [{}])
    assert m.collection_complete(meta)


def test_rerun_skips_when_the_collection_is_complete_and_restores_when_it_is_empty(data, monkeypatch):
    _, _, meta = saved()
    meta = {**meta, "status": "built", "embedding_model": m.EMBEDDING_MODEL, "embedding_revision": m.EMBEDDING_REVISION}
    (m.paths.index_dir("text") / "index_meta.json").write_text(json.dumps(meta))
    monkeypatch.setattr(m, "catalog_sha256", lambda: None)  # same catalog as the saved vectors (both unknown)
    monkeypatch.setattr(m, "SentenceTransformer", lambda *a, **k: pytest.fail("a rerun must not load the model"))

    m.main()  # ChromaDB is empty: restore from the saved files
    assert data.get_collection(m.COLLECTION).count() == 3
    m.main()  # now complete: skip
    assert data.get_collection(m.COLLECTION).count() == 3


def test_connect_retries_then_gives_up(monkeypatch):
    calls = []

    def unreachable(**kwargs):
        calls.append(1)
        raise ConnectionError("refused")

    monkeypatch.setattr(m.chromadb, "HttpClient", unreachable)
    monkeypatch.setattr(m.time, "sleep", lambda s: None)
    with pytest.raises(SystemExit, match="not reachable"):
        m.connect(attempts=3)
    assert len(calls) == 3
