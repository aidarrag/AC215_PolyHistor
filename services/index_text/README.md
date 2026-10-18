# index-text

Chunks each painting's catalog text, embeds the chunks and stores them in ChromaDB. Owner: Benedict.

- Document per painting: title, artist, date, medium, style; subjects; description.
- Chunking: a document stays whole up to 350 model tokens (counted with the model's own tokenizer); longer ones split at sentence boundaries with one sentence of overlap, each piece starting with the header line.
- Model: `BAAI/bge-base-en-v1.5` (768 dimensions) at a pinned revision, baked into the image. Documents are embedded as they are; queries get bge's instruction in front (search does that).
- Collection: `artworks-<DATA_VERSION>`, cosine distance, deleted and recreated on every load.
- The chunks and vectors are also saved as files: they are what DVC versions, and a machine whose ChromaDB is empty loads them in seconds instead of re-embedding.

| | |
| --- | --- |
| Reads | the catalog |
| Writes | the ChromaDB collection, and `data/indexes/<v>/text/`: `chunks.parquet`, `embeddings.npy`, `index_meta.json` (written last) |
| Skips when | the collection holds every chunk; **restores** from the saved files if they match the model, revision and catalog; otherwise re-embeds |
| Settings | `DATA_VERSION`, `FORCE_REBUILD`, `CHROMA_HOST`, `CHROMA_PORT` |

```bash
docker compose up -d chromadb
docker compose up --build --no-deps index-text
make test
```
