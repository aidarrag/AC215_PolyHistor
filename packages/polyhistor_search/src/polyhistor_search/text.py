"""Meaning search over Benedict's ChromaDB collection. Owner: Kyle.

How the vectors were built comes from the text index's own index_meta.json (Benedict's hand-off): the collection,
the embedding model at its pinned revision, and the query instruction. Queries therefore always use the same model
as the chunks, and a rebuild with another model needs no change here.

The model and the collection load once, on the first search (or call warm_up() at API startup), and every request
after that reuses them.

Scores: vectors are normalized and the collection uses cosine distance, so score = 1 - distance (higher is better).
A painting can have several chunks; it keeps its best one, which becomes matched_text.

Filters: date_from / date_to apply to the chunk's date_start (the painting's start year). Paintings with no known
date_start are left out whenever a date filter is set.

Where the text index lives (CHROMA_MODE):
  http      the ChromaDB server at CHROMA_HOST:CHROMA_PORT, which index-text filled (the default; what compose runs)
  embedded  no server: the saved vectors index-text wrote next to index_meta.json (chunks.parquet + embeddings.npy)
            are loaded into memory at startup and searched exactly, with numpy (one matrix product per query;
            the vectors are normalized, so cosine = dot). For a stateless deployment such as Cloud Run, where there
            is no ChromaDB container and the data folder is a read-only bucket mount. The API image carries only the
            HTTP Chroma client, so nothing Chroma-side runs in this mode; the answers are the same (exact instead
            of HNSW-approximate), in the same Candidate format.
"""

import json
import os
import time
from functools import lru_cache

import chromadb
from chromadb.api.models.Collection import Collection
from chromadb.config import Settings
from polyhistor_schema import Candidate, SearchFilters, paths
from polyhistor_schema.logging import duration, log
from sentence_transformers import SentenceTransformer

CHROMA_MODE = os.environ.get("CHROMA_MODE", "http")  # "http" (the chromadb container) or "embedded" (see above)
CHROMA_HOST = os.environ.get("CHROMA_HOST", "localhost")
CHROMA_PORT = int(os.environ.get("CHROMA_PORT", "8001"))  # compose maps the chromadb service to localhost:8001
# Several chunks can belong to one painting, so ask Chroma for more than top_k and keep each painting's best
OVERFETCH = 3


@lru_cache(maxsize=1)
def _index_meta() -> dict:
    """
    Load index metadata from index_meta.json.
    The index metadata includes the collection name, the
    embedding model, and the query instruction.
    """
    path = paths.index_dir("text") / "index_meta.json"
    meta = json.loads(path.read_text()) if path.exists() else {}
    if meta.get("status") in (None, "placeholder"):
        raise RuntimeError(
            f"No text index built for {paths.data_version()} ({path}). "
            "Build it with `docker compose up --no-deps index-text`"
        )
    return meta


@lru_cache(maxsize=1)
def _model() -> SentenceTransformer:
    """
    Load the embedding model specified in the index metadata.
    """
    meta = _index_meta()
    return SentenceTransformer(meta["embedding_model"], revision=meta.get("embedding_revision"))


class SavedVectors:
    """The saved text vectors searched in memory. Answers `query` the way the Chroma collection does (ids, documents,
    metadatas, distances, nearest first) for the two filters search_text uses, so search_text needs no branch."""

    def __init__(self, name: str, ids: list[str], texts: list[str], metadatas: list[dict], vectors):
        import numpy as np

        self.name, self.ids, self.texts, self.metadatas = name, ids, texts, metadatas
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        self.vectors = (vectors / np.where(norms == 0, 1, norms)).astype("float32")
        self.date_start = np.array(
            [m.get("date_start") if m.get("date_start") is not None else np.nan for m in metadatas], dtype="float64"
        )

    def count(self) -> int:
        return len(self.ids)

    def _mask(self, where: dict | None):
        """Chroma's filter syntax, for what _where() produces: {"date_start": {"$gte": y}} and $and of those.
        A chunk with no date_start fails every date condition, as in Chroma."""
        import numpy as np

        if not where:
            return np.ones(len(self.ids), dtype=bool)
        if "$and" in where:
            mask = np.ones(len(self.ids), dtype=bool)
            for cond in where["$and"]:
                mask &= self._mask(cond)
            return mask
        ((field, ops),) = where.items()
        if field != "date_start":
            raise ValueError(f"embedded text index: unsupported filter field {field!r}")
        mask = ~np.isnan(self.date_start)
        for op, value in ops.items():
            if op == "$gte":
                mask &= self.date_start >= value
            elif op == "$lte":
                mask &= self.date_start <= value
            else:
                raise ValueError(f"embedded text index: unsupported operator {op!r}")
        return mask

    def query(self, query_embeddings, n_results: int, where: dict | None = None, include=None) -> dict:
        import numpy as np

        q = np.asarray(query_embeddings[0], dtype="float32")
        q = q / (np.linalg.norm(q) or 1.0)
        scores = self.vectors @ q  # cosine similarity: both sides are unit vectors
        scores = np.where(self._mask(where), scores, -np.inf)
        order = [i for i in np.argsort(-scores)[:n_results] if np.isfinite(scores[i])]
        return {
            "ids": [[self.ids[i] for i in order]],
            "documents": [[self.texts[i] for i in order]],
            "metadatas": [[self.metadatas[i] for i in order]],
            "distances": [[float(1.0 - scores[i]) for i in order]],
        }


def _load_saved_vectors(meta: dict) -> SavedVectors:
    """The files index-text saved beside index_meta.json, checked against it (same count), into memory."""
    import numpy as np
    import pandas as pd

    folder = paths.index_dir("text")
    files = meta.get("files") or {}
    if not files or not all((folder / f).exists() for f in files.values()):
        raise RuntimeError(
            f"CHROMA_MODE=embedded needs the saved vectors next to {paths.show(folder)}/index_meta.json "
            f"({', '.join(files.values()) or 'chunks.parquet, embeddings.npy'}): build the text index "
            "with index-text, or pull the data version that has them"
        )
    started = time.time()
    rows = pd.read_parquet(folder / files["chunks"])
    vectors = np.load(folder / files["embeddings"])
    if not len(rows) == len(vectors) == meta["chunks"]:
        raise RuntimeError(
            f"Saved text vectors disagree with index_meta.json: {len(rows)} chunks, {vectors.shape} "
            f"vectors, meta says {meta['chunks']}"
        )
    saved = SavedVectors(
        meta["collection"],
        rows["chunk_id"].tolist(),
        rows["text"].tolist(),
        [json.loads(m) for m in rows["metadata"]],
        vectors,
    )
    log(
        "search_text",
        "LOADED",
        f"{saved.count():,} chunks x {vectors.shape[1]} into memory in "
        f"{duration(time.time() - started)} from the saved vectors in {paths.show(folder)} (exact cosine search)",
    )
    return saved


@lru_cache(maxsize=1)
def _collection() -> Collection:
    """
    The text index named in index_meta.json: the ChromaDB server's collection (CHROMA_MODE=http), or the saved
    vectors loaded into memory (CHROMA_MODE=embedded). Both answer .query() the same way.
    """
    meta = _index_meta()
    if CHROMA_MODE == "embedded":
        collection = _load_saved_vectors(meta)
        where = "in memory (saved vectors, no server)"
    elif CHROMA_MODE == "http":
        client = chromadb.HttpClient(host=CHROMA_HOST, port=CHROMA_PORT, settings=Settings(anonymized_telemetry=False))
        collection = client.get_collection(meta["collection"])
        where = f"ChromaDB at {CHROMA_HOST}:{CHROMA_PORT}"
    else:
        raise RuntimeError(f'CHROMA_MODE={CHROMA_MODE!r}: use "http" or "embedded"')
    log(
        "search_text",
        "LOADED",
        f"text index: collection {meta['collection']} ({collection.count():,} chunks) "
        f"{where}, {meta['embedding_model']} at revision {str(meta.get('embedding_revision'))[:7]}",
    )
    return collection


def warm_up() -> None:
    """Load the model and connect to the collection now
    instead of on the first search - reduces first-request latency."""
    _model()
    _collection()


def _where(filters: SearchFilters | None) -> dict | None:
    """SearchFilters -> a Chroma metadata filter on date_start (None means no filter)."""
    if filters is None:
        return None
    conditions = []
    # date filters
    if filters.date_from is not None:
        conditions.append({"date_start": {"$gte": filters.date_from}})
    if filters.date_to is not None:
        conditions.append({"date_start": {"$lte": filters.date_to}})
    # multiple conditions -> concat w/ $and (Chroma's syntax)
    if len(conditions) > 1:
        return {"$and": conditions}
    return conditions[0] if conditions else None


def search_text(query: str, filters: SearchFilters | None = None, top_k: int = 10) -> list[Candidate]:
    meta = _index_meta()
    started = time.time()
    # bge wants its instruction in front of queries !!!
    # (never in front of documents)
    vector = _model().encode(meta["query_instruction"] + query, normalize_embeddings=True)
    log(
        "search_text",
        "EMBED",
        f"query instruction + brief -> {meta['embedding_model']} -> {len(vector)} numbers "
        f"({duration(time.time() - started)})",
    )
    started = time.time()
    # OVERFETCH: ask Chroma for more than top_k*overfetch and keep each painting's best after
    hits = _collection().query(
        query_embeddings=[vector.tolist()],
        n_results=top_k * OVERFETCH,
        where=_where(filters),
        include=["documents", "metadatas", "distances"],
    )
    best: dict[str, Candidate] = {}
    # Chroma returns nearest first,
    # so a painting's first chunk is its best one
    # (recall ea painting can have multiple chunks)
    for text, chunk_meta, distance in zip(
        hits["documents"][0], hits["metadatas"][0], hits["distances"][0], strict=False
    ):
        artwork_id = chunk_meta["artwork_id"]
        if artwork_id in best:
            continue
        best[artwork_id] = Candidate(
            artwork_id=artwork_id,
            score=round(1.0 - distance, 4),
            found_by=["text"],
            matched_text=text,
            source_url=chunk_meta.get("source_url"),
        )
        if len(best) == top_k:
            break
    where = _where(filters)
    log(
        "search_text",
        "CHROMA",
        f"{len(hits['ids'][0])} nearest chunks in {meta['collection']}"
        + (f" with {_describe(filters)}" if where else "")
        + f" -> best chunk of {len(best)} paintings ({duration(time.time() - started)})\n"
        + "best: "
        + " · ".join(f"{c.matched_text.split('. ')[0]} {c.score:.2f}" for c in list(best.values())[:3]),
    )
    return list(best.values())


def _describe(filters: SearchFilters) -> str:
    """The date filter in words, for logs: "start year 1800-1899"."""
    return (
        f"start year {filters.date_from if filters.date_from is not None else '…'}–"
        f"{filters.date_to if filters.date_to is not None else '…'}"
    )
