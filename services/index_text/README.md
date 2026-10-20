# index-text

Chunks each painting's catalog text, embeds the chunks and stores them in ChromaDB, so search can find paintings by meaning ("rainy Paris street" finds Caillebotte's *Paris Street; Rainy Day*). Owner: Benedict.

| | |
| --- | --- |
| Reads | the catalog (`artworks.parquet`) and its `manifest.json` (checksum); when restoring, its own saved files |
| Writes | the ChromaDB collection `artworks-<DATA_VERSION>`, and `data/indexes/<v>/text/`: `chunks.parquet`, `embeddings.npy`, `index_meta.json` (written last) |
| Skips when | the collection holds every chunk; **restores** from the saved files if they match the model, revision and catalog (under a minute: 8 to 60 seconds measured); otherwise re-embeds (about 3 minutes on a laptop CPU) |
| Settings | `DATA_VERSION`, `FORCE_REBUILD`, `CHROMA_HOST`, `CHROMA_PORT`; rarely `CHROMA_COLLECTION` (overrides the name), `TEXT_EMBEDDING_MODEL` / `TEXT_EMBEDDING_REVISION` (a new model also needs the `ARG`s in the `Dockerfile` changed and the image rebuilt, since the container runs offline, and `QUERY_INSTRUCTION` in `src/main.py` checked: it is bge's) |

## How it works

1. **One document per painting.** From each catalog record: a header line (title, artist and date, medium, style), a line of AIC subject terms, then AIC's description if there is one. For example:
   ```
   The Races at Longchamp. Édouard Manet, 1866. Oil on canvas. Impressionism.
   Subjects: Century of Progress, Chicago World's Fairs, Competition, animals, ... horses, ... race, ...
   This freely executed painting captures the thrilling conclusion of a horse race at Longchamp, ...
   ```
   Only 718 of data-v1's 1,874 paintings have a description, so most documents are short (median 43 tokens without a description, 196 with one).
2. **Chunks that fit the model.** The model reads at most 512 tokens and would silently ignore the rest, so length is counted in the model's own tokens (catalog text averages about 1.7 tokens per word). A document of up to 350 tokens stays whole; a longer one is split at sentence boundaries, each piece starting with the header line (so it still names the painting) and usually overlapping the previous piece by one sentence (not the subjects line). A single sentence too long for a chunk is cut between words. Any chunk over the limit stops the step. data-v1: 1,874 documents → 1,954 chunks; 70 documents split, none truncated.
3. **Embeddings.** Each chunk becomes 768 numbers with `BAAI/bge-base-en-v1.5` (pinned revision, weights baked into the image), normalized to length 1. Documents are embedded as they are; search adds bge's instruction in front of queries only ("Represent this sentence for searching relevant passages: ").
4. **Store in ChromaDB.** One collection per data version, `artworks-<DATA_VERSION>`, deleted and recreated on every load so it never holds duplicates. Each entry: id = `chunk_id` (`aic:81533#0`, `#1`, ...), the chunk text, the vector, and metadata (`artwork_id`, `chunk_index`, `date_start` when known, `source_url`, `doc_type`, `license`, `embedding_model`, `dataset_version`). Cosine distance, so search's score is 1 − distance.
5. **Save and version.** The chunks and vectors are also written as files (`chunks.parquet`, `embeddings.npy`), which DVC versions in the bucket; ChromaDB is only the serving copy. `index_meta.json` (written last) records the model, revision, counts, distance, query instruction and catalog checksum; search reads it to embed queries the same way.
6. **Reruns.** Skip if the collection already holds every chunk; otherwise restore the saved vectors into ChromaDB if they match this model, revision and catalog (a fresh machine after `make pull-data`); otherwise embed everything again.

How search uses it (`packages/polyhistor_search`, Kyle): embed the query with the same model and instruction, ask ChromaDB for the nearest chunks, keep each painting's best chunk; that chunk's text is the "why it matched" snippet.

## Run it

Needs the catalog in `data/processed/<DATA_VERSION>/` (`make pull-data`, or preprocess) and the ChromaDB container running.

```bash
docker compose up -d chromadb                                   # start ChromaDB first
docker compose up --build --no-deps index-text                  # skip, restore from saved vectors, or build
FORCE_REBUILD=1 docker compose up --build --no-deps index-text  # re-embed even if built
make test-index-text                                            # this service's tests
```

`--no-deps` stops compose from also running ingest and preprocess. `FORCE_REBUILD=1` rewrites `chunks.parquet` and `embeddings.npy`, which DVC tracks: push them (`make push-data`) only when the new vectors are meant to replace the versioned ones. After a rebuild or restore, restart the API (`docker compose restart api`): it keeps its connection to the old collection.

## Check it worked

The last log line says what happened: `SKIPPED`, `RESTORED` or `BUILT`.

```
01:11:42  index-text    data-v1   START     collection artworks-data-v1, model BAAI/bge-base-en-v1.5, ChromaDB at chromadb:8000, ...
01:11:43  index-text    data-v1   SKIPPED   ChromaDB collection artworks-data-v1 already holds all 1,954 chunks
```

`data/indexes/<v>/text/index_meta.json` has the details; the collection itself is at http://localhost:8001/api/v1/collections. The tests (`make test-index-text`) cover the document template, chunking (header, limit, overlap), chunk metadata and when saved vectors may be reused; they need neither the model nor ChromaDB.
