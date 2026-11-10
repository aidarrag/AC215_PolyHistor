# api

FastAPI service that answers searches. Owner: Moksha.

## How it works

**At startup** (`src/main.py`, before it accepts requests):
1. Loads the catalog for `DATA_VERSION` into memory: one `Artwork` per painting. If the catalog is missing, it stops with a hint to run `make pull-data`.
2. Loads both search models and indexes (`warm_up()`): the CLIP model and the FAISS image index from `data/indexes/<v>/images/`, and the bge model plus a connection to the ChromaDB collection. The model weights are baked into the image, so nothing is downloaded. If an index isn't available yet, it logs a warning and carries on; the first search tries again.
3. Serves the dataset's image folder at `/images/`.

**For each search** (`POST /search`):
1. FastAPI checks the body against `SearchRequest`; anything invalid gets a 422 before any search runs.
2. It calls the search tool for the mode: `search_text`, `search_images`, or `search_combined` (both, merged) from `packages/polyhistor_search`.
3. It keeps only results that are in the catalog and attaches each painting's full record, so the page has titles, dates and image paths.
4. It logs a `REQUEST` line (where the request came from, with nginx's request id) and a `SEARCH` line (result count, time, top three). The search tools log their own steps in between.

| | |
| --- | --- |
| Reads | the catalog and images in `data/processed/<v>/`, the LLM tags in `data/tags/<TAGS_VERSION>/`, the image index in `data/indexes/<v>/images/`, the ChromaDB collection `artworks-<v>` |
| Serves | port 8000 (`localhost:8000`); the web page reaches it through nginx at `/api/*` |
| Settings | `DATA_VERSION`, `TAGS_VERSION`, `CHROMA_HOST`, `CHROMA_PORT`, `LOG_FORMAT` |
| Errors | 422 invalid request · 404 unknown painting or image · 503 an index isn't built for `DATA_VERSION` |

## Endpoints

| Endpoint | |
| --- | --- |
| `POST /search` | `{"query", "mode": "text" \| "image" \| "combined", "top_k": 1-50, "filters": {"date_from", "date_to"}}` → list of `SearchResult` (503 if an index isn't built) |
| `GET /artworks?artist=&title=&style=&tag=&date_from=&date_to=&limit=` | exact lookups (case-insensitive, part of a word is enough; `tag` matches the LLM tags and AIC subject terms) → list of `ArtworkWithTags`. Used by the agents' `find_paintings` tool |
| `GET /artworks/{id}` | one `Artwork` (404 if unknown) |
| `GET /artworks/{id}/tags` | its LLM tags (404 if it has none) |
| `GET /artworks/{id}/similar?top_k=` | paintings that look like it (CLIP image vectors) → list of `SearchResult` |
| `POST /artworks/neighbours` | `{"artwork_ids": [...], "k": 3}` → for each, the k most alike *among them* (CLIP cosine): `{id: [[other_id, score], ...]}`. Used by the agents' orchestrator |
| `GET /images/<id>.jpg` | the dataset's image files |
| `GET /health` | data version, models, git commit, catalog size |

Interactive docs with example requests: http://localhost:8000/docs.

## Run it

Needs the catalog and both indexes for `DATA_VERSION` (`make run` pulls them first; `make api` uses what's already on this machine) and ChromaDB running.

```bash
docker compose up -d chromadb                          # start ChromaDB first
docker compose up --build --no-deps api                # the API alone, on http://localhost:8000/docs
make api                                               # or: ChromaDB, the API and the web page together
make test-api                                          # this service's and the shared packages' tests (a tiny catalog, never data/)
```

`make rag-example` also runs in this container: one retrieval flow saved to `examples/`.
