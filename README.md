# PolyHistor

An AI assistant for curators: write a thematic brief, get paintings from the Art Institute of Chicago's public-domain collection, with grounded explanations. AC215, Fall 2026.

This is the **Milestone 2 skeleton**: every step of the pipeline runs end to end in Docker, with placeholder logic where a teammate's real code will go.

## Quick start

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/) (running) and [uv](https://docs.astral.sh/uv/getting-started/installation/); uv installs Python 3.11 for you.

```bash
cp .env.example .env        # fill in what you have; defaults work for the placeholder run
make run                    # builds the containers, builds anything still missing, serves the API on :8000
```

Then open http://localhost:8000/docs and try `POST /search` with `{"query": "rainy Paris street"}`.

No Docker handy? `make local` runs the pipeline steps with `uv` directly.

## Which command when

The pipeline (ingest, preprocess, both indexes) is a batch job that **produces** data and indexes. The API is a long-running server that only **reads** them. You build a `DATA_VERSION` once; after that you only start the API. To get a built version without rebuilding it, use `make pull-data` (see [Data layout and versioning](#data-layout-and-versioning)).

| Situation | Command | What happens |
| --- | --- | --- |
| Fresh clone, or you don't know what's in `data/` | `make run` | Builds whatever is missing for `DATA_VERSION`, then serves the API. Steps already built skip themselves (look for `"status": "skipped"` in the logs), so this is safe to rerun. |
| Fresh clone, and you want the real data without rebuilding | `make pull-data`, then `make api` | Downloads the versioned data from the GCS bucket with DVC. Needs bucket access (see below). |
| Data is built, you're working on the API or frontend | `make api` | Starts only ChromaDB and the API on the existing data. No pipeline step runs. Fastest. |
| You only want to (re)check the data and indexes | `make pipeline` | Runs the pipeline steps, skipping what's built, then stops. |
| You changed pipeline code and need to redo the current version | `make rebuild` | Forces every step to run again and **overwrites** that version. For a new AIC pull, prefer bumping `DATA_VERSION` (e.g. `data-v2`) instead. |

"Built" means: `processed/<DATA_VERSION>/manifest.json` exists (ingest and preprocess), or an index's `index_meta.json` has a real status, not `"placeholder"` (index steps). Placeholder steps always rerun because they're cheap.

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

## Start here: where your code goes

| Who | Your job | Fill in | Test with |
| --- | --- | --- | --- |
| **Alex** | **1. The data:** 50-painting fixture; full `data-v1` (1,874 paintings). | `fetch_aic()` in `services/ingest/src/main.py`; `map_aic_record()` in `services/preprocess/src/main.py`; `services/preprocess/src/build_fixture.py` | `make local` |
| **Alex** | **2. Data versioning:** DVC + the GCS bucket, so every machine gets the same `data-v1` without rerunning the pipeline. | `services/data_versioning`; `make pull-data` / `make push-data` | A fresh clone gets `data-v1` with `make pull-data` |
| **Alex** | **3. LLM tags, EDA, viewer:** Claude Haiku tags for AIC + WikiArt; the data EDA report; a local viewer. | `services/tag`; `services/preprocess/eda`, `services/preprocess/viewer` | `make eda`, `make viewer` |
| **Andrew** | CLIP image vectors into FAISS. | `build_index()` in `services/index_images/src/main.py` | `make local` (needs images: see below) |
| **Benedict** | Text chunks embedded into ChromaDB. Chunking and the document template already run; swap them if you like. | `embed_and_store()` in `services/index_text/src/main.py` | `make local` with a Chroma server running (see [Working on your piece](#working-on-your-piece)) |
| **Kyle** | The two search tools. `rrf_merge` and `search_combined` are done. | `search_text()` in `packages/polyhistor_search/src/polyhistor_search/text.py`; `search_images()` in `images.py` | Through the API with `MOCK_MODE=false` (see below) |
| **Moksha** | API, Docker, compose, the VM. | `services/api/src/main.py`, root files | `make api`, http://localhost:8000/docs |

Each file's docstring and `TODO` lists the steps.

### Who is waiting on whom

```
Alex's 50-painting fixture ──► Andrew (needs images) ──┐
  (real descriptions,      └──► Benedict (needs text) ──┴──► Kyle (needs both indexes) ──► real API results
   image_url filled in)
```

The fixture is 50 real paintings with descriptions and `image_url` filled in, so `DOWNLOAD_IMAGES=1 make local` gives Andrew 50 images and Benedict real text in about a minute. To rebuild it: `cd services/preprocess && uv run --env-file ../../.env python -m src.build_fixture`.

### Hand-offs between people

These formats cross from one person's code to another's. They're agreed contracts, like the shared schema: change one only after telling whoever reads it.

| From → to | What | Format |
| --- | --- | --- |
| Alex → everyone | The catalog | `artworks.parquet`, one row per `Artwork` (`polyhistor_schema.models`) |
| Andrew → Kyle | Image index | `indexes/<v>/images/faiss.index` (vectors normalized to length 1, `IndexFlatIP`) + `id_map.json`: `{"0": "aic:20684", ...}`, FAISS row → `artwork_id` |
| Benedict → Kyle | Text index | ChromaDB collection `CHROMA_COLLECTION` (default `artworks`); one entry per `DocumentChunk`: id = `chunk_id`, document = `text`, metadata = `artwork_id`, `chunk_index`, `date_start`, `source_url`, `doc_type`, `embedding_model`, `dataset_version` |
| Andrew, Benedict → Kyle | Models | Kyle embeds queries with the **same** `CLIP_MODEL` and `TEXT_EMBEDDING_MODEL` |
| Kyle → Moksha | Search results | `list[Candidate]` from `search_text`, `search_images`, `search_combined` |
| Every pipeline step → `make run` | "Done" marker | `manifest.json` (preprocess) or `index_meta.json` with a `status` other than `"placeholder"` (indexes); this is what makes reruns skip |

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
  raw/wikiart/imagesinfo.csv, images/     Alex: Painter by Numbers metadata + images (103,250 paintings)
  processed/data-v1/artworks.parquet
  processed/data-v1/images/<id>.jpg
  processed/data-v1/manifest.json       # snapshot date, counts, checksum, git commit
  indexes/data-v1/images/               # faiss.index, id_map.json, index_meta.json
  indexes/data-v1/text/                 # index_meta.json (the vectors live in the ChromaDB server)
  tags/tags-v2c/aic-data-v1.jsonl, wikiart-wikiart.jsonl   # LLM tags in use (one row per painting)
  tags/aic-data-v1.jsonl, tags/wikiart-wikiart.jsonl       # tags-v1, the first run; tags/samples/: WikiArt sample
  tag_eval/, viewer/                    # make tag-eval runs and make viewer data: local only, not versioned
```

We pull from AIC once, freeze the result as `data-v1`, and every container reads `DATA_VERSION` from the environment and writes it into every log line. A new pull or a processing change means a new version (`data-v2`), never an overwrite. Indexes are built from one version and belong to it.

**data-v1** (pulled Oct 14, 2026): all 1,874 public-domain AIC paintings that have an image. 1,851 images (AIC refuses 23 image files), 718 with a catalog description, 1,272 with subject terms. Counts and checksum: `data/processed/data-v1/manifest.json`.

**Getting it:** `make pull-data` downloads it, with WikiArt and the LLM tags, from `gs://polyhistor-215-project-data/dvc_store` (for that exact version, `git checkout data-v1` first). Credentials, first one found wins: the key at `../secrets/gcp-key.json`;  or your own Google login (g.harvard) (`gcloud auth application-default login`); on the GCP VM, the VM's service account (grant it Storage Object Viewer). Git tracks only the small `*.dvc` pointer files under `data/`.

**LLM tags** (tags-v2c, Oct 16): Claude Haiku tags every painting with object type, subjects, themes, one mood, period, place and context; mood, period and object type come from fixed lists. All 1,874 AIC paintings and 103,250 WikiArt works are tagged (from image + metadata, except 10,000 WikiArt tagged earlier from metadata only and the 23 AIC paintings without an image; `basis` in each row says which). Tags are separate files, so `data-v1` itself never changes. **Teammates: get them with `make pull-data`; don't rerun tagging** (it costs API credits; Alex runs it). Prompts are versioned files in `services/tag/prompts/`, scored on a 40-painting eval set with `make tag-eval` (`reports/ms2/tagging-eval/`); full runs go through the Message Batches API (`make tag-batch`, half price).

**Versioning a new build:** `make push-data`, then commit the `.dvc` files it lists and tag the version (`data-v2`, ...) on `main` after the merge.

## Open decisions and who owns them

The skeleton fixes the **interfaces** (the shared schema, the paths, what each step reads and writes, the make targets). How each piece is built and hosted is its owner's call. We aim for standard practice, not shortcuts that only work because the first dataset is small, and we'll rewire the skeleton once each piece settles. Decide, then update this list and tell whoever is affected.

| Owner | Open decision | Affects |
| --- | --- | --- |
| **Alex** | **Decided: data versioning.** DVC in a container (`services/data_versioning`); private bucket `polyhistor-215-project-data`, remote `dvc_store/`. Tracks the raw sources (AIC snapshot, WikiArt), `processed/<v>/` and the LLM tags, plus an index once its `index_meta.json` status is real (not `"placeholder"`). Access by IAM grant (Storage Object Viewer), not shared keys. | Everyone; the VM |
| **Alex** | **Decided: the real pull.** `INGEST_MODE`, `DOWNLOAD_IMAGES`, `MAX_RECORDS`, `SNAPSHOT_DATE` are in `.env.example`; `data-v1` is frozen. | Everyone downstream |
| **Benedict** | **ChromaDB as a server.** Where the shared instance runs (e.g. a service on the GCP VM, or a managed vector database), how teammates and the API reach it (`CHROMA_HOST`/`CHROMA_PORT`), how `DATA_VERSION` maps to it (e.g. one collection per version, `artworks-data-v1`), and how it's backed up. The compose `chromadb` service with `./data/chroma` is a local-dev placeholder. | Kyle (search_text), Moksha (API config, VM) |
| **Benedict + Kyle** | **Text embedding model** (`TEXT_EMBEDDING_MODEL=TBD`). Queries must be embedded with the same model as the chunks. | Both |
| **Andrew** | **CLIP model** (pin `CLIP_MODEL`) and **how model weights get into containers**: downloaded once at image build, not at every container start. Where `faiss.index` is shared is part of Alex's DVC setup. | Kyle (same model for queries), Moksha (API image) |
| **Kyle** | **Loading models and indexes once** (cached, not per request) and **which dependencies the search package needs** (CLIP, FAISS, Chroma client). Add them to `packages/polyhistor_search/pyproject.toml` and tell Moksha to re-lock the API. | Moksha (API image size, startup time) |
| **Moksha** | Switch `MOCK_MODE` to `false` once real search lands; warm up models at API startup vs on the first request; catalog storage if the collection grows a lot (pandas or DuckDB instead of objects in memory); deployment on the VM. | Frontend |
| **Team** | **Frontend owner.** | Moksha (API shape) |

## Working on your piece

1. **Branch from `main`** and open a pull request back into `main`. Keep PRs small and merge at least daily. (At the deadline we cut the `milestone2` branch from `main` and submit its commit hash.)
2. **Dependencies:** add them to **your** `pyproject.toml`, run `uv lock` in that folder (or `make lock`), and commit the `uv.lock`. **Kyle:** the API installs your package, so after adding dependencies to `packages/polyhistor_search/pyproject.toml`, also run `uv lock` in `services/api` and commit that `uv.lock` too.
3. **Test on the fixture first.** `make local` runs the pipeline without Docker and reads `.env` (values in your shell win, e.g. `DOWNLOAD_IMAGES=1 make local`). One step only: `cd services/<yours> && uv run --env-file ../../.env python -m src.main`.
   - **Benedict:** your step needs a Chroma server. Start one with `docker compose up -d chromadb` (it listens on port 8001, or `CHROMA_HOST_PORT` from `.env`), then `CHROMA_HOST=localhost CHROMA_PORT=8001 make local`.
   - **Kyle:** your package has no `main.py`; test it through the API with mock fallback off, so errors show instead of mock results: `cd services/api && MOCK_MODE=false uv run --env-file ../../.env uvicorn src.main:app --reload`, then `POST /search` at http://localhost:8000/docs. Unbuilt tools answer `501`. For a quick check without the server: `cd services/api && uv run python -c "from polyhistor_search import search_text; print(search_text('rainy street'))"`.
4. **Then in Docker:** `make run` (or `make rebuild` after changing a pipeline step whose output already exists).
5. **Pipeline owners:** once your step builds the real thing, write a real `status` (not `"placeholder"`) into your `index_meta.json` so reruns skip it. Ingest and preprocess skip once `manifest.json` exists.
6. **Own an open decision?** Settle it, then update [the table](#open-decisions-and-who-owns-them) in the same pull request.

The API runs in mock mode until Kyle's tools are built (`MOCK_MODE=auto`), so frontend work can start now.

## Make targets

| Command | What it does |
| --- | --- |
| `make run` | Build what's missing, then serve the API on :8000 |
| `make pipeline` | Data and indexes only (skips what's built) |
| `make rebuild` | Redo every pipeline step for `DATA_VERSION`, overwriting it |
| `make api` | API and ChromaDB only (no pipeline), on existing data or the fixture |
| `make pull-data` / `make push-data` | Download a versioned `DATA_VERSION` from the bucket / version and upload a built one (DVC) |
| `make data-status` | Compare local data with the bucket |
| `make tag SOURCE=aic\|wikiart` | Alex only: LLM tags into `data/tags/<prompt>/` (add `ARGS="--limit 200"` to try a few first) |
| `make tag-batch SOURCE=wikiart PROMPT=tags-v2c` | Alex only: same tagging via the Message Batches API (half price, results within 24 h); rerun to check and collect |
| `make tag-eval PROMPT=tags-v2c` | Alex only: score a prompt on the 40-painting eval set; `reports/ms2/tagging-eval/` |
| `make eda` | EDA of the raw AIC records and WikiArt CSV, in its own container: `reports/ms2/eda/eda-data-v1.html` |
| `make viewer` | In its own container: paintings with their LLM tags and % tag overlap, tag versions side by side, and the EDA report, at http://localhost:8765/services/preprocess/viewer/ (run `make pull-data` first) |
| `make local` | Pipeline without Docker |
| `make lock` | Refresh every `uv.lock` |
| `make logs` | Save the last run's logs to `reports/ms2/logs/` |
| `make clean` | Delete generated data |

Port already in use (another copy of the stack, a tutorial)? Set `API_HOST_PORT`, `CHROMA_HOST_PORT` or `VIEWER_PORT` in `.env`.

## Milestone 2 checklist

- [ ] GCP VM running Docker, screenshot in `reports/ms2/`
- [ ] `make run` works from a fresh clone on the VM
- [x] Real AIC ingest and preprocess, frozen as `data-v1` (Alex)
- [ ] Text chunks embedded into ChromaDB (Benedict)
- [ ] CLIP vectors in FAISS (Andrew)
- [ ] `search_text`, `search_images`, `search_combined` working; RAG example saved to `examples/rag_example_01.json` (Kyle)
- [ ] API serving real results; logs and sample input/output in `reports/ms2/` and `examples/` (Moksha)
- [ ] Minimum frontend: brief in, 10 cards out (owner TBD)
- [ ] Commit hash on the `milestone2` branch submitted on Canvas by Oct 20, 10 PM ET
