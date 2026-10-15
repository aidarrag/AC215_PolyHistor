"""Index text: Artwork -> text document -> chunks -> embeddings -> ChromaDB. Owner: Benedict.

Embeds every chunk with TEXT_EMBEDDING_MODEL (BAAI/bge-base-en-v1.5 at a pinned revision) and stores it in the
ChromaDB collection for this DATA_VERSION (CHROMA_COLLECTION, default "artworks-<DATA_VERSION>"), one entry per
DocumentChunk. A rebuild deletes and recreates the collection, so it never holds duplicates.

Chunking: a painting's document stays whole if it fits in CHUNK_MAX_TOKENS model tokens; a longer one is split at
sentence boundaries with one sentence of overlap, and every piece starts with the painting's header line. Tokens are
counted with the model's own tokenizer, and a chunk over the limit stops the step instead of being silently truncated.

Hand-off to Kyle (also written to index_meta.json): vectors are normalized and the collection uses cosine distance,
so score = 1 - distance. Documents are embedded as they are; queries get QUERY_INSTRUCTION in front.

Output: vectors in ChromaDB + data/indexes/<DATA_VERSION>/text/index_meta.json
"index_meta.json" gets a real status ("built") only after every vector is stored and counted, and a rerun skips
this step only if the collection still holds that many chunks (after `make pull-data` it doesn't: the vectors live
in the Chroma server, not in DVC).
"""

import json
import os
import re
import time
from datetime import datetime, timezone

import chromadb
import pandas as pd
from chromadb.config import Settings
from chromadb.errors import InvalidCollectionException
from sentence_transformers import SentenceTransformer
from tokenizers import Tokenizer

from polyhistor_schema import Artwork, DocumentChunk, paths
from polyhistor_schema.logging import log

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

CHUNK_MAX_TOKENS = 350  # header included; well under bge's 512, and small enough for focused chunks of long texts
ENCODE_BATCH = 32
ADD_BATCH = 256

SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def build_document(a: Artwork) -> str:
    """The fixed template agreed with Kyle (he searches what this produces)."""
    head = ". ".join(x for x in [a.title, ", ".join(x for x in [a.artist, a.date_display] if x), a.medium, a.style] if x)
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
        return header + "\n" + "".join(("\n" if new_line else " ") * (i > 0) + u for i, (u, new_line) in enumerate(units))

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
            client = chromadb.HttpClient(host=CHROMA_HOST, port=CHROMA_PORT,
                                         settings=Settings(anonymized_telemetry=False))
            client.heartbeat()
            return client
        except Exception as err:
            if attempt == attempts:
                raise SystemExit(f"ChromaDB not reachable at {CHROMA_HOST}:{CHROMA_PORT}: {err}")
            log("index_text", level="warning", status="waiting_for_chroma", attempt=attempt, error=str(err)[:200])
            time.sleep(wait)


def chunk_metadata(c: DocumentChunk) -> dict:
    meta = {"artwork_id": c.artwork_id, "chunk_index": c.chunk_index, "date_start": c.date_start,
            "source_url": c.source_url, "doc_type": c.doc_type, "license": c.license,
            "embedding_model": c.embedding_model, "dataset_version": c.dataset_version}
    return {k: v for k, v in meta.items() if v is not None}  # Chroma rejects None (11 paintings have no date_start)


def embed_and_store(chunks: list[DocumentChunk], model: SentenceTransformer) -> dict:
    """Embed every chunk (normalized, no instruction) and store it in a fresh collection; returns stats for the meta."""
    started = time.time()
    vectors = model.encode([c.text for c in chunks], batch_size=ENCODE_BATCH, normalize_embeddings=True,
                           convert_to_numpy=True, show_progress_bar=False)
    embed_seconds = round(time.time() - started, 1)

    client = connect()
    if COLLECTION in {c.name for c in client.list_collections()}:
        client.delete_collection(COLLECTION)
    collection = client.create_collection(COLLECTION, metadata={
        "hnsw:space": "cosine", "dataset_version": paths.data_version(),
        "embedding_model": EMBEDDING_MODEL, "embedding_revision": EMBEDDING_REVISION or "latest",
    })
    for start in range(0, len(chunks), ADD_BATCH):
        batch = chunks[start : start + ADD_BATCH]
        collection.add(
            ids=[c.chunk_id for c in batch],
            embeddings=vectors[start : start + ADD_BATCH].tolist(),
            documents=[c.text for c in batch],
            metadatas=[chunk_metadata(c) for c in batch],
        )
    stored = collection.count()
    if stored != len(chunks):
        raise SystemExit(f"Stored {stored} vectors in {COLLECTION}, expected {len(chunks)}")
    return {"status": "built", "embedding_dim": int(vectors.shape[1]), "embed_seconds": embed_seconds}


def already_built() -> bool:
    """A real index exists for this DATA_VERSION: index_meta.json says so AND the Chroma collection holds every chunk."""
    meta_path = paths.index_dir("text") / "index_meta.json"
    if not meta_path.exists():
        return False
    meta = json.loads(meta_path.read_text())
    if meta.get("status") == "placeholder":
        return False
    try:
        stored = connect().get_collection(meta["collection"]).count()
    except (KeyError, ValueError, InvalidCollectionException) as err:
        log("index_text", level="warning", status="rebuilding", reason=f"collection missing: {err}")
        return False
    if stored != meta.get("chunks"):
        log("index_text", level="warning", status="rebuilding",
            reason=f"{meta['collection']} holds {stored} chunks, index_meta.json expects {meta.get('chunks')}")
        return False
    return True


def main() -> None:
    if not paths.force_rebuild() and already_built():
        log("index_text", status="skipped", reason=f"{paths.data_version()} already indexed; FORCE_REBUILD=1 to redo")
        return
    df = pd.read_parquet(paths.catalog_path())
    artworks = [Artwork.from_row(row) for row in df.to_dict(orient="records")]

    model = SentenceTransformer(EMBEDDING_MODEL, revision=EMBEDDING_REVISION)
    count_tokens = token_counter(model)
    chunks = [c for a in artworks for c in chunk(a, build_document(a), count_tokens)]

    # Never embed a truncated chunk: the model would silently drop its end
    tokens = [count_tokens(c.text) for c in chunks]
    limit = min(CHUNK_MAX_TOKENS, model.max_seq_length)
    too_long = [c.chunk_id for c, n in zip(chunks, tokens) if n > limit]
    if too_long:
        raise SystemExit(f"{len(too_long)} chunks exceed {limit} tokens, e.g. {too_long[:5]}")
    log("index_text", status="embedding", documents=len(artworks), chunks=len(chunks), largest_chunk_tokens=max(tokens),
        embedding_model=EMBEDDING_MODEL, collection=COLLECTION)

    stats = embed_and_store(chunks, model)

    out = paths.index_dir("text")
    out.mkdir(parents=True, exist_ok=True)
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
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "dataset_version": paths.data_version(),
    }
    (out / "index_meta.json").write_text(json.dumps(meta, indent=2))
    log("index_text", **{k: v for k, v in meta.items() if k != "dataset_version"})


if __name__ == "__main__":
    main()
