# api

FastAPI service that answers searches. Owner: Moksha.

At startup it loads the catalog (`artworks.parquet`) into memory and both search models (baked into the image), so the first search is fast. Each search calls `packages/polyhistor_search` and attaches the full catalog record to every result; results not in the catalog are dropped.

| Endpoint | |
| --- | --- |
| `POST /search` | `{"query", "mode": "text" \| "image" \| "combined", "top_k": 1-50, "filters": {"date_from", "date_to"}}` → list of `SearchResult` (503 if an index isn't built) |
| `GET /artworks/{id}` | one `Artwork` (404 if unknown) |
| `GET /images/<id>.jpg` | the dataset's image files |
| `GET /health` | data version, models, git commit, catalog size |

Interactive docs with example requests: http://localhost:8000/docs.

```bash
make api      # ChromaDB + API + web page, on data already pulled or built
make test     # tests/ plus the shared packages' tests, on a tiny catalog (never data/)
```

`make rag-example` also runs in this container: one retrieval flow saved to `examples/`.
