# PolyHistor

An AI assistant for curators: write a thematic brief, get matching paintings from the Art Institute of Chicago's public-domain collection, with the catalog text that explains each match. AC215, Fall 2026.

```
                         pipeline (batch, runs once per data version)                         app (always on)
AIC API ─► ingest ─► preprocess ─┬─► index-images (CLIP ─► FAISS) ──────────┐
                                 └─► index-text (bge ─► ChromaDB) ───────────┴─► api (:8000) ─► web page (:3000)
                 data versioned with DVC in a GCS bucket (make pull-data / make push-data)
```

## Quick start

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/) running, and for the real data the [gcloud CLI](https://cloud.google.com/sdk/docs/install) with read access to the bucket.

```bash
cp .env.example .env                       # the defaults work
gcloud auth application-default login      # once: lets the DVC container read the bucket
make pull-data                             # the versioned dataset data-v1 (1,874 paintings) from the bucket
make run                                   # builds what isn't downloaded, then starts the API and the web page
```

Open **http://localhost:3000**, type a brief (e.g. *rainy Paris streets in the 19th century*), and the matching paintings appear as cards. The API is at http://localhost:8000/docs.

**No bucket access?** `make fixture` runs the same pipeline and app on 50 paintings committed in `fixtures/`, as a separate data version (`fixture`), with no credentials needed.

## Commands

| Command | When | What it does |
| --- | --- | --- |
| `make pull-data` | New machine | Downloads the data (and any index already pushed) that the committed `.dvc` files point to |
| `make run` | First run, or to see the whole pipeline | Runs every container in order. Steps whose output already exists for `DATA_VERSION` skip themselves, so only what's missing is built |
| `make api` | Every day after that | Starts ChromaDB, the API and the web page only |
| `make fixture` | Quick test, or no bucket access | Everything on the 50-painting fixture, as `DATA_VERSION=fixture` |
| `make rebuild` | After changing index code | Rebuilds both indexes for `DATA_VERSION` |
| `make pipeline` | Building a new data version | Pipeline steps only, e.g. `DATA_VERSION=data-v2 INGEST_MODE=aic DOWNLOAD_IMAGES=1 make pipeline` |
| `make push-data` | After building a new version or index | Versions it with DVC, uploads it, and prints the git commands to commit the `.dvc` files |
| `make data-status` | Checking | Compares local data with the bucket |
| `make rag-example` | MS2 evidence | One retrieval flow, brief → retrieved context, saved to `examples/rag_example_01.json` |
| `make logs` | MS2 evidence | Saves every container's logs to `reports/ms2/logs/` |
| `make test` | Before a pull request | Runs every service's tests inside its own container (about a minute; never touches `data/`) |
| `make down` / `make clean` | Housekeeping | Stop the containers / also delete generated data (keeps the `.dvc` files) |

## Containers

Each container has its own `Dockerfile` and `README.md`; each Python service also has a `pyproject.toml` with a committed `uv.lock` and a `tests/` folder; `docker-compose.yml` wires them together and `make run` starts them in order.

| Container | Folder | Reads | Writes |
| --- | --- | --- | --- |
| `ingest` | `services/ingest` | AIC search API (or the fixture) | `data/raw/aic/<date>/records.jsonl` |
| `preprocess` | `services/preprocess` | the raw snapshot | `data/processed/<v>/artworks.parquet` (the catalog), `images/`, `manifest.json` |
| `index-images` | `services/index_images` | catalog + images | `data/indexes/<v>/images/`: `faiss.index`, `id_map.json`, `embeddings.npy` |
| `index-text` | `services/index_text` | catalog | chunks + vectors in ChromaDB, saved as `data/indexes/<v>/text/chunks.parquet` + `embeddings.npy` |
| `chromadb` | image `chromadb/chroma:0.5.23` | | the vector database the text index lives in |
| `api` | `services/api` | catalog, both indexes | `GET /health`, `GET /artworks/{id}`, `POST /search`, `GET /images/...` |
| `frontend` | `services/frontend` | the API | the web page on :3000 (nginx forwards `/api/*` to the API) |
| `data-versioning` | `services/data_versioning` | `data/`, the bucket | DVC push/pull (`make pull-data` / `push-data`); not part of `make run` |

How our folders map to the course's [project template](https://github.com/dlops-io/project-setup-template/tree/milestone2): `ingest` = data-collector; `preprocess`, `index-images`, `index-text` = data-processor (split by step and by modality); `api` = api-service; `frontend` = frontend-app. The template's other services (MCP, training, deployment) belong to later milestones.

Shared code lives in `packages/`: `polyhistor_schema` (data formats, file paths, logging), `polyhistor_search` (the search tools the API calls) and `polyhistor_clip` (the pinned CLIP model, shared by indexing and search).

## Data and versioning

**data-v1** (pulled from AIC on Oct 14, 2026): all 1,874 public-domain AIC paintings with an image; 1,851 images (AIC refuses 23 files), 718 with a catalog description. It is frozen: new data is a new version (`data-v2`), never an overwrite.

- **DVC** versions `data/` in the bucket `gs://polyhistor-215-project-data/dvc_store`. Git holds only small `.dvc` pointer files; the commit tagged `data-v1` points to exactly this dataset.
- **Every container reads `DATA_VERSION`** from the environment and writes it into each log line, so the logs show which version each container used. `manifest.json` records the counts, a checksum and the git commit that built the catalog.
- **Credentials never go in git.** The DVC container uses, in order: a service-account key mounted from `../secrets/`, your own `gcloud auth application-default login` (mounted read-only), or on a GCP VM the VM's service account.

## MS2 evidence

- **Logs:** `reports/ms2/logs/` (`make logs`)
- **Retrieval example:** `examples/rag_example_01.json`, one complete flow from a brief to the retrieved context (`make rag-example`)
- **Data versions:** `data/*.dvc`, the `data-v1` git tag, `data/processed/<v>/manifest.json`

## Team

| Area | Owner |
| --- | --- |
| Ingest, preprocess, data versioning | Alex |
| Image index (CLIP, FAISS) | Andrew |
| Text index (chunking, embeddings, ChromaDB) | Benedict |
| Search tools, retrieval example | Kyle |
| API, web page, Docker and compose | Moksha |

## More

- [docs/architecture.md](docs/architecture.md): how the pieces connect, the formats passed between them, and how reruns skip finished work
- [docs/development.md](docs/development.md): working on one component, testing it, adding dependencies
- [docs/decisions.md](docs/decisions.md): design decisions and what's still open
- [docs/mockup.md](docs/mockup.md): the MS1 wireframes and what the MS2 web page keeps and defers from them
