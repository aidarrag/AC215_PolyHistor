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
"""

import json
import os
import time
from functools import lru_cache

import chromadb
from chromadb.api.models.Collection import Collection
from chromadb.config import Settings
from sentence_transformers import SentenceTransformer

from polyhistor_schema import Candidate, SearchFilters, paths
from polyhistor_schema.logging import duration, log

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
        raise RuntimeError(f"No text index built for {paths.data_version()} ({path}). "
                           "Build it with `docker compose up --no-deps index-text`")
    return meta


@lru_cache(maxsize=1)
def _model() -> SentenceTransformer:
    """
    Load the embedding model specified in the index metadata.
    """
    meta = _index_meta()
    return SentenceTransformer(meta["embedding_model"], revision=meta.get("embedding_revision"))


@lru_cache(maxsize=1)
def _collection() -> Collection:
    """
    Load the collection specified in the index metadata.
    """
    meta = _index_meta()
    client = chromadb.HttpClient(host=CHROMA_HOST, port=CHROMA_PORT, settings=Settings(anonymized_telemetry=False))
    collection = client.get_collection(meta["collection"])
    log("search_text", "LOADED", f"text index: ChromaDB collection {meta['collection']} ({collection.count():,} chunks), "
        f"{meta['embedding_model']} at revision {str(meta.get('embedding_revision'))[:7]}")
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
    log("search_text", "EMBED", f'query instruction + brief -> {meta["embedding_model"]} -> {len(vector)} numbers '
        f"({duration(time.time() - started)})")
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
    for text, chunk_meta, distance in zip(hits["documents"][0], hits["metadatas"][0], hits["distances"][0]):
        artwork_id = chunk_meta["artwork_id"]
        if artwork_id in best:
            continue
        best[artwork_id] = Candidate(artwork_id=artwork_id, score=round(1.0 - distance, 4), found_by=["text"],
                                     matched_text=text, source_url=chunk_meta.get("source_url"))
        if len(best) == top_k:
            break
    where = _where(filters)
    log("search_text", "CHROMA", f"{len(hits['ids'][0])} nearest chunks in {meta['collection']}"
        + (f" with {_describe(filters)}" if where else "")
        + f" -> best chunk of {len(best)} paintings ({duration(time.time() - started)})\n"
        + "best: " + " · ".join(f"{c.matched_text.split('. ')[0]} {c.score:.2f}" for c in list(best.values())[:3]))
    return list(best.values())


def _describe(filters: SearchFilters) -> str:
    """The date filter in words, for logs: "start year 1800-1899"."""
    return f"start year {filters.date_from if filters.date_from is not None else '…'}–" \
           f"{filters.date_to if filters.date_to is not None else '…'}"
