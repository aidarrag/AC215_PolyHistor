# Architecture

How PolyHistor's pieces connect: what each container does, the formats passed between them, how data is versioned, and how reruns skip work that's already done.

## Two halves

**The pipeline** is a batch job. It turns the AIC collection into a catalog and two search indexes, then stops. It runs once per data version.

**The app** is always on. The API loads the catalog and indexes and answers searches; the web page calls the API.

```
                 ┌──────────────────────────── pipeline ────────────────────────────┐
AIC search API ─►│ ingest ─► preprocess ─┬─► index-images ─► faiss.index, id_map.json │
                 │                       └─► index-text ───► ChromaDB collection     │
                 └───────────────────────────────────────────────────────────────────┘
                                   │ data/ on disk (versioned with DVC)
                                   ▼
browser ─► frontend (nginx :3000) ─/api/*─► api (FastAPI :8000) ─► polyhistor_search ─► FAISS + ChromaDB
                                                │
                                                └─► catalog (artworks.parquet), images
```

`docker-compose.yml` enforces the order: each pipeline container starts only after the one before it exits successfully (`service_completed_successfully`), and the API starts after both indexes. Every service mounts `./data` at `/data` and gets the same `DATA_VERSION`.

## The containers

Each container's own README has the details: what it reads and writes, when it skips, its settings, and how to run it alone.

| Container | Role | Details |
| --- | --- | --- |
| ingest | Pulls raw records from the AIC search API (or copies the fixture) | [services/ingest](../services/ingest/README.md) |
| preprocess | Raw records → the catalog (`artworks.parquet`), images, `manifest.json` | [services/preprocess](../services/preprocess/README.md) |
| index-images | CLIP image vectors → FAISS | [services/index_images](../services/index_images/README.md) |
| index-text | Chunks → bge vectors → ChromaDB, also saved as files | [services/index_text](../services/index_text/README.md) |
| chromadb | The vector database server (`chromadb/chroma:0.5.23`); index-text and the API talk to it over HTTP | — |
| api | FastAPI: search, catalog records, images, health | [services/api](../services/api/README.md) |
| mcp | The agents' tools over MCP (streamable HTTP, `/mcp`); each tool calls the API | [services/mcp](../services/mcp/README.md) |
| agent | The lens sub-agents and the orchestrator (`POST /exhibits`); calls Claude and the mcp tools | [services/agent](../services/agent/README.md) |
| frontend | The web page; nginx forwards `/api/*` to the API and `/agent/*` to the agents | [services/frontend](../services/frontend/README.md) |
| data-versioning | DVC push and pull to the bucket; not part of `make run` | [services/data_versioning](../services/data_versioning/README.md) |

How they map to the course's [project template](https://github.com/dlops-io/project-setup-template/tree/milestone2): `ingest` is the data-collector; `preprocess`, `index-images` and `index-text` are the data-processor, split by step and by modality; `api` is the api-service; `frontend` is the frontend-app. The template's other services (MCP, model training and serving, workflows, deployment) belong to later milestones.

**The agent layer.** `agent ─► mcp ─► api`: lens sub-agents (visual, artist, historical, literary) each turn a brief into themes and search several times per theme through the mcp tools, which call the API; an orchestrator merges their candidate pools and explanations into the concept graph and picks the final 10. The plan is in the [README](../README.md#the-agent-layer); the orchestrator's workflow is an [open decision](decisions.md#open).

## How search works

`packages/polyhistor_search`:
- **`search_text(query)`**: embeds `"Represent this sentence for searching relevant passages: " + query` with bge (the instruction goes on queries only), asks Chroma for the nearest chunks, keeps each painting's best chunk. Score = 1 − cosine distance (about 0.3 to 0.75).
- **`search_images(text=query)`**: embeds the query with CLIP's text encoder and searches the FAISS image vectors. Score = cosine similarity (about 0.2 to 0.4 for text queries). `search_images(artwork_id=...)` finds paintings that look like a given one.
- **`search_combined(query)`**: runs both and merges them with **reciprocal rank fusion**: each list adds 1 / (60 + rank) to a painting's score, so paintings found by both rank highest, and `found_by` lists both tools.
- Date filters use the painting's start year (Chroma metadata for text; the catalog plus a FAISS ID selector for images, so a filter never shortens the result list).
- Each tool reads its index's `index_meta.json` to use the exact model, revision and collection the index was built with, and loads the model and index once per process.

## Formats passed between components

These are agreed contracts: change one only after telling whoever reads it.

| From → to | Format |
| --- | --- |
| preprocess → everyone | `artworks.parquet`, one row per `Artwork` (`packages/polyhistor_schema/models.py`) |
| index-images → search | `faiss.index` + `id_map.json` (`{"0": "aic:20684", ...}`) + `embeddings.npy`, row-aligned; settings in `index_meta.json` |
| index-text → search | Chroma collection `artworks-<v>`: id = `chunk_id` (`aic:20684#0`), document = chunk text, metadata = `artwork_id`, `chunk_index`, `date_start`, `source_url`, `license`, `embedding_model`, `dataset_version`; settings in `index_meta.json` |
| search → api | `list[Candidate]`: `artwork_id`, `score`, `found_by`, `matched_text`, `source_url`; one per painting, best first |
| api → web page | `list[SearchResult]`: a `Candidate` plus the full `Artwork` |

`packages/polyhistor_schema` holds these formats (`models.py`), every file location (`paths.py`: never hard-code a path) and the shared logger (`logging.py`: one readable line per event, stamped with `DATA_VERSION`; `LOG_FORMAT=json` for JSON). `packages/polyhistor_clip` is the only place CLIP is loaded, so indexing and search embed identically.

## Data versioning

```
data/                                      (gitignored; DVC versions it)
  raw/aic/<date>/                          real AIC pulls                   ┐
  processed/data-v1/artworks.parquet       the catalog                      │ in DVC
  processed/data-v1/images/<id>.jpg                                         │ (data/raw/aic.dvc,
  processed/data-v1/manifest.json                                           │  data/processed/data-v1.dvc,
  indexes/data-v1/images/                  image index                      │  data/indexes/data-v1/*.dvc)
  indexes/data-v1/text/                    saved text vectors               ┘
  chroma/                                  ChromaDB's storage (rebuilt from indexes/<v>/text/)
  raw/fixture/, processed/fixture/, indexes/fixture/   `make fixture` (never versioned)
```

- **How DVC works here:** `make push-data` computes a fingerprint (md5) of each folder, uploads the contents to the bucket filed by fingerprint, and writes a small `.dvc` file with that fingerprint. Git commits the `.dvc` file. `make pull-data` reads the `.dvc` files and downloads exactly that content. Checking out an older commit (e.g. the `data-v1` tag) and pulling gives that commit's data.
- **Versions are frozen.** A new AIC pull or a processing change is a new `DATA_VERSION`. Ingest and preprocess refuse to build the fixture into a real version, or real data into `fixture`.
- **Indexes belong to the version they were built from** (`indexes/<v>/`), and the Chroma collection is named after it.

## Reruns: skip, restore or build

Every pipeline step checks whether its output already exists for `DATA_VERSION` before doing anything:

| Step | Skips when | Otherwise |
| --- | --- | --- |
| ingest, preprocess | `processed/<v>/manifest.json` exists | builds the version |
| index-images | `index_meta.json` says `built` for the same data version, CLIP model and image files (a fingerprint of every image), and the files hold that many rows | rebuilds |
| index-text | the Chroma collection holds every chunk in `index_meta.json` | **restores** from `chunks.parquet` + `embeddings.npy` if they match the model, revision and catalog checksum (seconds); else re-embeds (minutes) |

`index_meta.json` and `manifest.json` are written last, so a step that crashes midway never looks finished. `FORCE_REBUILD=1` (used by `make rebuild`) skips the checks.

## Credentials

No secret is in the repo or in an image. Only the data-versioning container needs cloud access, and it uses, first found: a service-account key mounted read-only from `../secrets/gcp-key.json` (outside the repo), your own `gcloud auth application-default login` (mounted read-only from `~/.config/gcloud`), or on a GCP VM the VM's attached service account. Bucket access is granted per account with IAM (Storage Object Viewer to read).
