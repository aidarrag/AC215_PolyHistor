"""Index text: Artwork -> text document -> chunks -> embeddings -> ChromaDB. Owner: Benedict.

Embeds every chunk with TEXT_EMBEDDING_MODEL (BAAI/bge-base-en-v1.5 at a pinned revision) and stores it in the
ChromaDB collection for this DATA_VERSION (CHROMA_COLLECTION, default "artworks-<DATA_VERSION>"), one entry per
DocumentChunk. A rebuild deletes and recreates the collection, so it never holds duplicates.

Chunking: a painting's document stays whole if it fits in CHUNK_MAX_TOKENS model tokens; a longer one is split at
sentence boundaries with one sentence of overlap, and every piece starts with the painting's header line. Tokens are
counted with the model's own tokenizer, and a chunk over the limit stops the step instead of being silently truncated.

Hand-off to Kyle (also written to index_meta.json): vectors are normalized and the collection uses cosine distance,
so score = 1 - distance. Documents are embedded as they are; queries get QUERY_INSTRUCTION in front.

Output: vectors in ChromaDB + data/indexes/<DATA_VERSION>/text/
  chunks.parquet    one row per chunk: chunk_id, text, metadata (JSON), in the same order as embeddings.npy
  embeddings.npy    the normalized float32 vectors, row-aligned with chunks.parquet
  index_meta.json   model, counts, files, catalog checksum; written last, with status "built"
The two data files are the versioned artifact (make push-data puts them in DVC); ChromaDB is the serving copy.

Reruns, in order:
  1. the collection already holds every chunk                      -> skip
  2. it doesn't (a fresh machine after `make pull-data`), but the    -> restore: load the saved vectors into Chroma
     saved files match this model, revision, catalog and count          (seconds; the model isn't even loaded)
  3. anything else, or FORCE_REBUILD=1 (make rebuild)                -> embed everything again
"""

import json
import os
import re
import time
from datetime import UTC, datetime

import chromadb
import numpy as np
import pandas as pd
from chromadb.config import Settings
from chromadb.errors import InvalidCollectionException
from polyhistor_schema import Artwork, DocumentChunk, paths
from polyhistor_schema.logging import duration, log
from sentence_transformers import SentenceTransformer
from tokenizers import Tokenizer

# Keep in step with the model baked into the image (services/index_text/Dockerfile)
DEFAULT_MODEL = "BAAI/bge-base-en-v1.5"
DEFAULT_REVISION = "a5beb1e3e68b9ab74eb54cfd186867f64f240e1a"  # Hugging Face commit, Feb 2024
_model_env = os.environ.get("TEXT_EMBEDDING_MODEL", "")
EMBEDDING_MODEL = _model_env if _model_env not in ("", "TBD", "unset") else DEFAULT_MODEL  # older .env files say TBD
EMBEDDING_REVISION = os.environ.get("TEXT_EMBEDDING_REVISION") or (
    DEFAULT_REVISION if EMBEDDING_MODEL == DEFAULT_MODEL else None
)
# bge's instruction for short queries against passages. Queries only, never documents; it changes with the model
QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "

COLLECTION = os.environ.get("CHROMA_COLLECTION") or f"artworks-{paths.data_version()}"
CHROMA_HOST = os.environ.get("CHROMA_HOST", "localhost")
CHROMA_PORT = int(os.environ.get("CHROMA_PORT", "8001"))  # compose maps the chromadb service to localhost:8001

CHUNKS_FILE = "chunks.parquet"
EMBEDDINGS_FILE = "embeddings.npy"

CHUNK_MAX_TOKENS = 350  # header included; well under bge's 512, and small enough for focused chunks of long texts
ENCODE_BATCH = 32
ADD_BATCH = 256

SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def build_document(a: Artwork) -> str:
    """The fixed template agreed with Kyle (he searches what this produces)."""
    head = ". ".join(
        x for x in [a.title, ", ".join(x for x in [a.artist, a.date_display] if x), a.medium, a.style] if x
    )
    parts = [head + "."]
    if a.subjects:
        parts.append("Subjects: " + ", ".join(a.subjects) + ".")
    if a.description:
        parts.append(a.description)
    return "\n".join(parts)


def token_counter(model: SentenceTransformer):
    """Counts tokens exactly as the model sees them ([CLS] and [SEP] included), without truncating."""
    tok = Tokenizer.from_str(model.tokenizer.backend_tokenizer.to_str())  # a copy: the model's own one stays as is
    tok.no_truncation()
    tok.no_padding()
    return lambda text: len(tok.encode(text).ids)


def split_document(text: str, count_tokens, max_tokens: int = CHUNK_MAX_TOKENS) -> list[str]:
    """The document itself if it fits; otherwise sentence-aligned pieces of at most max_tokens, one sentence of
    overlap, each starting with the header line (the document's first line) so it still names the painting."""
    if count_tokens(text) <= max_tokens:
        return [text]
    header, _, body = text.partition("\n")

    def render(units: list[tuple[str, bool]]) -> str:
        """units are (text, starts_a_line): keep the document's line breaks inside a piece."""
        return (
            header + "\n" + "".join(("\n" if new_line else " ") * (i > 0) + u for i, (u, new_line) in enumerate(units))
        )

    def fits(units) -> bool:
        return count_tokens(render(units)) <= max_tokens

    units: list[tuple[str, bool]] = []
    for line in body.split("\n"):
        for i, sentence in enumerate(s for s in SENTENCE_END.split(line) if s):
            if fits([(sentence, True)]):
                units.append((sentence, i == 0))
                continue
            run, new_line = [], i == 0  # a sentence too long on its own: cut it into word runs that fit
            for word in sentence.split():
                if run and not fits([(" ".join(run + [word]), True)]):
                    units.append((" ".join(run), new_line))
                    run, new_line = [], False
                run.append(word)
            units.append((" ".join(run), new_line))

    pieces, current = [], []
    for unit in units:
        if current and not fits(current + [unit]):
            pieces.append(current)
            last = current[-1]
            # One sentence of overlap, unless it's the subjects list or leaves no room for the next sentence
            overlap = [last] if not last[0].startswith("Subjects:") and fits([last, unit]) else []
            current = overlap
        current = current + [unit]
    pieces.append(current)
    return [render(p) for p in pieces]


def chunk(a: Artwork, text: str, count_tokens) -> list[DocumentChunk]:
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
        for i, piece in enumerate(split_document(text, count_tokens))
    ]


def connect(attempts: int = 30, wait: float = 2.0) -> chromadb.ClientAPI:
    """Compose starts this step once the chromadb container has started, not once it answers: retry for a minute."""
    for attempt in range(1, attempts + 1):
        try:
            client = chromadb.HttpClient(
                host=CHROMA_HOST, port=CHROMA_PORT, settings=Settings(anonymized_telemetry=False)
            )
            client.heartbeat()
            return client
        except Exception as err:
            if attempt == attempts:
                raise SystemExit(f"ChromaDB not reachable at {CHROMA_HOST}:{CHROMA_PORT}: {err}") from err
            log(
                "index_text",
                "WAITING",
                f"ChromaDB at {CHROMA_HOST}:{CHROMA_PORT} not answering yet (attempt {attempt})",
            )
            time.sleep(wait)


def chunk_metadata(c: DocumentChunk) -> dict:
    meta = {
        "artwork_id": c.artwork_id,
        "chunk_index": c.chunk_index,
        "date_start": c.date_start,
        "source_url": c.source_url,
        "doc_type": c.doc_type,
        "license": c.license,
        "embedding_model": c.embedding_model,
        "dataset_version": c.dataset_version,
    }
    return {k: v for k, v in meta.items() if v is not None}  # Chroma rejects None (11 paintings have no date_start)


def store(ids: list[str], texts: list[str], metadatas: list[dict], vectors: np.ndarray) -> None:
    """Put the chunks into a fresh collection (deleted and recreated, so never duplicates) and check the count."""
    client = connect()
    if COLLECTION in {c.name for c in client.list_collections()}:
        client.delete_collection(COLLECTION)
    collection = client.create_collection(
        COLLECTION,
        metadata={
            "hnsw:space": "cosine",
            "dataset_version": paths.data_version(),
            "embedding_model": EMBEDDING_MODEL,
            "embedding_revision": EMBEDDING_REVISION or "latest",
        },
    )
    for start in range(0, len(ids), ADD_BATCH):
        end = start + ADD_BATCH
        collection.add(
            ids=ids[start:end],
            embeddings=vectors[start:end].tolist(),
            documents=texts[start:end],
            metadatas=metadatas[start:end],
        )
    stored = collection.count()
    if stored != len(ids):
        raise SystemExit(f"Stored {stored} vectors in {COLLECTION}, expected {len(ids)}")


def embed_and_store(chunks: list[DocumentChunk], model: SentenceTransformer) -> tuple[np.ndarray, dict]:
    """Embed every chunk (normalized, no instruction) and store it; returns the vectors and stats for the meta."""
    started = time.time()
    vectors = model.encode(
        [c.text for c in chunks],
        batch_size=ENCODE_BATCH,
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=False,
    ).astype(np.float32)
    embed_seconds = round(time.time() - started, 1)
    store([c.chunk_id for c in chunks], [c.text for c in chunks], [chunk_metadata(c) for c in chunks], vectors)
    return vectors, {"status": "built", "embedding_dim": int(vectors.shape[1]), "embed_seconds": embed_seconds}


def save_vectors(chunks: list[DocumentChunk], vectors: np.ndarray) -> None:
    """The versioned artifact: chunks and their vectors as files, so another machine restores instead of re-embedding."""
    out = paths.index_dir("text")
    out.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(
        {
            "chunk_id": [c.chunk_id for c in chunks],
            "text": [c.text for c in chunks],
            "metadata": [json.dumps(chunk_metadata(c)) for c in chunks],
        }
    ).to_parquet(out / CHUNKS_FILE, index=False)
    np.save(out / EMBEDDINGS_FILE, vectors)


def catalog_sha256() -> str | None:
    """The catalog checksum from preprocess's manifest: saved vectors are only reused for the same catalog."""
    manifest = paths.manifest_path()
    return json.loads(manifest.read_text()).get("catalog_sha256") if manifest.exists() else None


def restorable(meta: dict) -> str | None:
    """Why the saved vectors can't be reused, or None when they can (same model, revision, catalog, count)."""
    folder = paths.index_dir("text")
    files = meta.get("files") or {}
    if not files or not all((folder / f).exists() for f in files.values()):
        return "no saved vectors"
    if (meta.get("embedding_model"), meta.get("embedding_revision")) != (EMBEDDING_MODEL, EMBEDDING_REVISION):
        return f"saved vectors are from {meta.get('embedding_model')}@{meta.get('embedding_revision')}"
    if meta.get("catalog_sha256") != catalog_sha256():
        return "saved vectors are from another catalog"
    return None


def restore(meta: dict) -> None:
    """Load the saved chunks and vectors into Chroma: no model, no embedding."""
    folder = paths.index_dir("text")
    started = time.time()
    rows = pd.read_parquet(folder / meta["files"]["chunks"])
    vectors = np.load(folder / meta["files"]["embeddings"])
    if not len(rows) == len(vectors) == meta["chunks"] or vectors.shape[1] != meta["embedding_dim"]:
        raise SystemExit(
            f"Saved text vectors disagree: {len(rows)} chunks, {vectors.shape} vectors, "
            f"index_meta.json {meta['chunks']} x {meta['embedding_dim']}; FORCE_REBUILD=1 to re-embed"
        )
    store(rows["chunk_id"].tolist(), rows["text"].tolist(), [json.loads(m) for m in rows["metadata"]], vectors)
    log(
        "index_text",
        "RESTORED",
        f"{len(rows):,} chunks loaded into ChromaDB collection {COLLECTION} in "
        f"{duration(time.time() - started)} from the saved vectors in {paths.show(folder)} (no re-embedding)",
        chunks=len(rows),
    )


def built_meta() -> dict | None:
    """index_meta.json for this DATA_VERSION when it describes a real build (not a placeholder), else None."""
    meta_path = paths.index_dir("text") / "index_meta.json"
    if not meta_path.exists():
        return None
    meta = json.loads(meta_path.read_text())
    return None if meta.get("status") in (None, "placeholder") else meta


def collection_complete(meta: dict) -> bool:
    """The Chroma collection holds every chunk index_meta.json lists."""
    try:
        stored = connect().get_collection(meta["collection"]).count()
    except (KeyError, ValueError, InvalidCollectionException):
        log("index_text", "CHECK", f"ChromaDB has no collection {meta.get('collection')} yet")
        return False
    if stored != meta.get("chunks"):
        log(
            "index_text",
            "CHECK",
            f"ChromaDB collection {meta['collection']} holds {stored:,} of {meta.get('chunks'):,} chunks",
        )
        return False
    return True


def main() -> None:
    started = time.time()
    log(
        "index_text",
        "START",
        f"collection {COLLECTION}, model {EMBEDDING_MODEL}, ChromaDB at {CHROMA_HOST}:{CHROMA_PORT}, "
        f"writes {paths.show(paths.index_dir('text'))}",
    )
    meta = None if paths.force_rebuild() else built_meta()
    if meta is not None:
        if collection_complete(meta):
            log(
                "index_text", "SKIPPED", f"ChromaDB collection {COLLECTION} already holds all {meta['chunks']:,} chunks"
            )
            return
        why_not = restorable(meta)
        if why_not is None:
            restore(meta)
            return
        log("index_text", "REBUILD", f"can't reuse the saved vectors: {why_not}")
    df = pd.read_parquet(paths.catalog_path())
    artworks = [Artwork.from_row(row) for row in df.to_dict(orient="records")]

    model = SentenceTransformer(EMBEDDING_MODEL, revision=EMBEDDING_REVISION)
    count_tokens = token_counter(model)
    chunks = [c for a in artworks for c in chunk(a, build_document(a), count_tokens)]

    # Never embed a truncated chunk: the model would silently drop its end
    tokens = [count_tokens(c.text) for c in chunks]
    limit = min(CHUNK_MAX_TOKENS, model.max_seq_length)
    too_long = [c.chunk_id for c, n in zip(chunks, tokens, strict=False) if n > limit]
    if too_long:
        raise SystemExit(f"{len(too_long)} chunks exceed {limit} tokens, e.g. {too_long[:5]}")
    log(
        "index_text",
        "EMBEDDING",
        f"{len(artworks):,} paintings -> {len(chunks):,} chunks (largest {max(tokens)} tokens, "
        f"limit {CHUNK_MAX_TOKENS}), embedding on CPU",
    )

    vectors, stats = embed_and_store(chunks, model)
    save_vectors(chunks, vectors)

    out = paths.index_dir("text")
    meta = {
        "status": stats["status"],
        "collection": COLLECTION,
        "documents": len(artworks),
        "chunks": len(chunks),
        "documents_split": sum(1 for c in chunks if c.chunk_index == 1),
        "chunk_max_tokens": CHUNK_MAX_TOKENS,
        "largest_chunk_tokens": max(tokens),
        "embedding_model": EMBEDDING_MODEL,
        "embedding_revision": EMBEDDING_REVISION,
        "embedding_dim": stats["embedding_dim"],
        "normalized": True,
        "distance": "cosine",
        "score": "1 - distance",
        "query_instruction": QUERY_INSTRUCTION,
        "embed_seconds": stats["embed_seconds"],
        "files": {"chunks": CHUNKS_FILE, "embeddings": EMBEDDINGS_FILE},
        "catalog_sha256": catalog_sha256(),
        "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "dataset_version": paths.data_version(),
    }
    (out / "index_meta.json").write_text(json.dumps(meta, indent=2))
    log(
        "index_text",
        "BUILT",
        f"{len(chunks):,} chunks ({meta['embedding_dim']} numbers each) embedded in "
        f"{duration(stats['embed_seconds'])} -> ChromaDB collection {COLLECTION}, saved to {paths.show(out)}: "
        f"{CHUNKS_FILE}, {EMBEDDINGS_FILE}\ndetails: {paths.show(out / 'index_meta.json')} (model revision, chunking, "
        f"catalog checksum); total {duration(time.time() - started)}",
        **meta,
    )


if __name__ == "__main__":
    main()
