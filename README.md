# PolyHistor

An AI assistant for curators: write a thematic brief, get paintings from the Art Institute of Chicago's public-domain collection, with grounded explanations. AC215, Fall 2026.

This is the **Milestone 2 skeleton**: every step of the pipeline runs end to end in Docker, with placeholder logic where a teammate's real code will go.

## Quick start

```bash
cp .env.example .env        # fill in what you have; defaults work for the placeholder run
make run                    # builds every container, runs the pipeline, serves the API on :8000
```

Then open http://localhost:8000/docs and try `POST /search` with `{"query": "rainy Paris street"}`.

No Docker handy? `make local` runs the pipeline steps with `uv` directly.

## How the pieces fit

```
ingest ──► preprocess ──► index-images ──┐
                     └──► index-text ────┴──► api ──► frontend (TBD)
                              │
                          chromadb
```

| Step | Folder | Owner | Input | Output |
| --- | --- | --- | --- | --- |
| Ingest | `services/ingest` | Alex | AIC API (or the fixture) | `data/raw/aic/<date>/records.jsonl` |
| Preprocess | `services/preprocess` | Alex | Raw snapshot | `data/processed/<version>/artworks.parquet`, `images/`, `manifest.json` |
| Text index | `services/index_text` | Benedict | The catalog | Chunks + embeddings in ChromaDB, `index_meta.json` |
| Image index | `services/index_images` | Andrew | The catalog + images | `faiss.index`, `id_map.json`, `index_meta.json` |
| Search tools | `packages/polyhistor_search` | Kyle | The two indexes | `search_text`, `search_images`, `search_combined` |
| API, Docker, compose | `services/api`, root files | Moksha | Kyle's tools | `GET /health`, `GET /artworks/{id}`, `POST /search` |

## Shared contracts (read before coding)

`packages/polyhistor_schema` holds the formats everyone agrees on:

- `Artwork`: one painting in the catalog (Alex produces it)
- `DocumentChunk`: one chunk in the vector database (Benedict produces it)
- `SearchRequest`, `SearchFilters`: what the API accepts
- `Candidate`: what every search tool returns (Kyle produces it)
- `paths`: where every file lives; use these helpers, never hard-code paths
- `logging.log(step, **fields)`: one-line JSON logs stamped with the data version

**Changing a contract?** Tell the team first and get a thumbs-up. A quiet change here breaks someone else's code.

## Data layout and versioning

```
data/                                   # never committed (see .gitignore)
  raw/aic/<snapshot-date>/records.jsonl
  processed/data-v1/artworks.parquet
  processed/data-v1/images/<id>.jpg
  processed/data-v1/manifest.json       # snapshot date, counts, checksum, git commit
  indexes/data-v1/images/
  indexes/data-v1/text/
```

We pull from AIC once, freeze the result as `data-v1`, and every container reads `DATA_VERSION` from the environment and writes it into every log line. A new pull or a processing change means a new version (`data-v2`), never an overwrite.

## Working on your piece

1. Your code goes in your folder's `src/main.py` (Kyle: `packages/polyhistor_search/src/`). The `TODO` notes say what to replace.
2. Add dependencies to **your** `pyproject.toml`, then run `uv lock` in that folder (or `make lock`) and commit the `uv.lock`.
3. Test on the fixture first: `make local`, or `cd services/<yours> && uv run python -m src.main`.
4. Branch, then open a pull request into `main`. Keep PRs small and merge at least daily.

The API runs in mock mode until Kyle's tools are built (`MOCK_MODE=auto`), so frontend work can start now.

## Make targets

| Command | What it does |
| --- | --- |
| `make run` | Build and run everything, API on :8000 |
| `make pipeline` | Data and indexes only |
| `make api` | API only, on existing data or the fixture |
| `make local` | Pipeline without Docker |
| `make lock` | Refresh every `uv.lock` |
| `make logs` | Save the last run's logs to `reports/ms2/logs/` |
| `make clean` | Delete generated data |

## Milestone 2 checklist

- [ ] GCP VM running Docker, screenshot in `reports/ms2/`
- [ ] `make run` works from a fresh clone on the VM
- [ ] Real AIC ingest and preprocess, frozen as `data-v1` (Alex)
- [ ] Text chunks embedded into ChromaDB (Benedict)
- [ ] CLIP vectors in FAISS (Andrew)
- [ ] `search_text`, `search_images`, `search_combined` working; RAG example saved to `examples/rag_example_01.json` (Kyle)
- [ ] API serving real results; logs and sample input/output in `reports/ms2/` and `examples/` (Moksha)
- [ ] Minimum frontend: brief in, 10 cards out (owner TBD)
- [ ] Commit hash on the `milestone2` branch submitted on Canvas by Oct 20, 10 PM ET
