"""Index text: Artwork -> text document -> chunks -> embeddings -> ChromaDB. Owner: Benedict.

Placeholder for now: builds the documents and chunks and records what it would index, so the
pipeline runs end to end. Benedict replaces embed_and_store() with the real thing.

Output: vectors in ChromaDB (collection CHROMA_COLLECTION) + data/indexes/<DATA_VERSION>/text/index_meta.json
"""

import json
import os

import pandas as pd

from polyhistor_schema import Artwork, DocumentChunk, paths
from polyhistor_schema.logging import log

EMBEDDING_MODEL = os.environ.get("TEXT_EMBEDDING_MODEL", "unset")
COLLECTION = os.environ.get("CHROMA_COLLECTION", "artworks")


def build_document(a: Artwork) -> str:
    """The fixed template agreed with Kyle (he searches what this produces)."""
    head = ". ".join(x for x in [a.title, ", ".join(x for x in [a.artist, a.date_display] if x), a.medium, a.style] if x)
    parts = [head + "."]
    if a.subjects:
        parts.append("Subjects: " + ", ".join(a.subjects) + ".")
    if a.description:
        parts.append(a.description)
    return "\n".join(parts)


def chunk(a: Artwork, text: str, max_words: int = 300, overlap: int = 50) -> list[DocumentChunk]:
    """Word-based placeholder chunker (~400 tokens). Benedict may swap in a token-based one."""
    words = text.split()
    pieces, start = [], 0
    while True:
        pieces.append(" ".join(words[start : start + max_words]))
        if start + max_words >= len(words):
            break
        start += max_words - overlap
    return [
        DocumentChunk(
            chunk_id=f"{a.artwork_id}#{i}",
            artwork_id=a.artwork_id,
            text=piece,
            source_url=a.source_url,
            license=a.description_license,
            chunk_index=i,
            date_start=a.date_start,
            dataset_version=a.dataset_version,
            embedding_model=EMBEDDING_MODEL,
        )
        for i, piece in enumerate(pieces)
    ]


def embed_and_store(chunks: list[DocumentChunk]) -> str:
    """TODO Benedict: embed each chunk.text and add to ChromaDB with chunk metadata
    (artwork_id, chunk_index, date_start, source_url, doc_type, embedding_model, dataset_version).
    ChromaDB runs as the `chromadb` compose service at CHROMA_HOST:CHROMA_PORT."""
    return "placeholder"


def main() -> None:
    df = pd.read_parquet(paths.catalog_path())
    artworks = [Artwork.from_row(row) for row in df.to_dict(orient="records")]
    chunks = [c for a in artworks for c in chunk(a, build_document(a))]
    status = embed_and_store(chunks)

    out = paths.index_dir("text")
    out.mkdir(parents=True, exist_ok=True)
    meta = {"status": status, "collection": COLLECTION, "documents": len(artworks), "chunks": len(chunks),
            "embedding_model": EMBEDDING_MODEL, "dataset_version": paths.data_version()}
    (out / "index_meta.json").write_text(json.dumps(meta, indent=2))
    log("index_text", **{k: v for k, v in meta.items() if k != "dataset_version"})


if __name__ == "__main__":
    main()
