# PolyHistor

An AI assistant for curators. Write a thematic brief, such as *rainy Paris streets in the 19th century*, and PolyHistor finds matching paintings in the Art Institute of Chicago's public-domain collection, with the catalog text that explains each match.

It searches two ways at once: **by meaning**, comparing the brief with each painting's catalog text, and **by look**, comparing it with the paintings themselves through CLIP, a model that puts text and images in the same space. Paintings both searches agree on rank first. AC215, Fall 2026.

![The PolyHistor web page: a brief, and the matching paintings as cards](reports/ms2/screenshots/web-page.png)

![Every container after `make run`: the pipeline steps finished with exit code 0, ChromaDB, the API and the web page running](reports/ms2/screenshots/containers.png)

## Quick start

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/) running and, for the real data, the [gcloud CLI](https://cloud.google.com/sdk/docs/install) with read access to the bucket.

```bash
cp .env.example .env                       # the defaults work
gcloud auth application-default login      # once: lets the data-versioning container read the bucket
make pull-data                             # data-v1 and its indexes from the bucket (about 35 s)
make run                                   # every container in order, then the API and the web page
```

Open **http://localhost:3000**, type a brief, and the matching paintings appear as cards. The API's interactive docs are at http://localhost:8000/docs.

**No bucket access?** `make fixture` runs the same pipeline on 50 paintings committed in the repo, with no credentials. Every other command is in [docs/development.md](docs/development.md#all-commands).

## How it's built

```
                pipeline: runs once per data version                                  app: always on
AIC API ─► ingest ─► preprocess ─┬─► index-images (CLIP ─► FAISS) ───────┐
                                 └─► index-text (bge ─► ChromaDB) ────────┴─► api (:8000) ─► frontend (:3000)
            data versioned with DVC in a GCS bucket: make pull-data / make push-data
```

Each step is its own container with a `Dockerfile` and a README; the Python ones also have a uv-managed `pyproject.toml` with a committed `uv.lock`, and tests (`make test`). `docker-compose.yml` runs them in order.

| Container | Does | Details |
| --- | --- | --- |
| ingest | Pulls public-domain paintings from the AIC API | [services/ingest](services/ingest/README.md) |
| preprocess | Builds the catalog (one record per painting) and downloads the images | [services/preprocess](services/preprocess/README.md) |
| index-images | Embeds every image with CLIP into a FAISS index | [services/index_images](services/index_images/README.md) |
| index-text | Chunks and embeds the catalog text into ChromaDB | [services/index_text](services/index_text/README.md) |
| api | FastAPI: searches both indexes and merges the results | [services/api](services/api/README.md) |
| frontend | The web page | [services/frontend](services/frontend/README.md) |
| data-versioning | DVC: pushes and pulls versioned data to the bucket | [services/data_versioning](services/data_versioning/README.md) |

Code shared between containers (data formats, file paths, logging, the search tools, the CLIP model) is in [packages/](packages/README.md). How everything connects: [docs/architecture.md](docs/architecture.md).

## Data

**data-v1**, pulled from AIC on Oct 14, 2026: all 1,874 public-domain AIC paintings with an image (1,851 image files; AIC refuses 23). It is frozen: new data becomes a new version, never an overwrite. DVC stores it in `gs://polyhistor-215-project-data/dvc_store`, and git holds small `.dvc` pointer files, so a commit always identifies exactly one dataset. Every container logs the data version it used.

## MS2 evidence

- **Logs:** [reports/ms2/logs/](reports/ms2/logs/README.md), with a guide to reading them: pulling the data, the pipeline on `data-v1` (with traced searches) and on sample data, the tests, and the retrieval example
- **Retrieval example:** [examples/rag_example_01.json](examples/rag_example_01.json), one complete flow from a brief to the retrieved context
- **Screenshots:** [reports/ms2/screenshots/](reports/ms2/screenshots/)
- **Mock-up:** [docs/mockup.md](docs/mockup.md), the MS1 wireframes and what the MS2 web page keeps and defers from them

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
