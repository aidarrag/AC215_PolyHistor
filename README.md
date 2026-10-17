# PolyHistor

An AI assistant for curators: write a thematic brief, get paintings from the Art Institute of Chicago's public-domain collection, with grounded explanations. AC215, Fall 2026.

Milestone 2: every step of the pipeline runs end to end in Docker on the real, DVC-versioned dataset (`data-v1`, 1,874 paintings).

## Quick start

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/) (running) and [uv](https://docs.astral.sh/uv/getting-started/installation/); uv installs Python 3.11 for you.

```bash
cp .env.example .env        # defaults are fine
make pull-data              # the real data-v1 from the bucket with DVC (needs access: see "Data layout and versioning")
make run                    # builds what isn't in DVC (the text vectors, a few minutes the first time), serves the API on :8000
```

Then open **http://localhost:3000**, type a brief, and the matching paintings appear as cards. The API itself is at http://localhost:8000/docs (try `POST /search`). The first search after the API starts takes about a minute while it loads the models.

**No bucket access (e.g. graders), or just a quick test?** `make fixture` runs everything on the committed 50-painting sample instead, as its own version `fixture`: it downloads those 50 images on the first run and never touches `data-v1`. No Docker handy? `make fixture-local` (or `make local` on pulled data) runs the pipeline steps with `uv` directly.

## Which command when

The pipeline (ingest, preprocess, both indexes) is a batch job that **produces** data and indexes. The API is a long-running server that only **reads** them. You build a `DATA_VERSION` once; after that you only start the API. To get a built version without rebuilding it, use `make pull-data` (see [Data layout and versioning](#data-layout-and-versioning)).

| Situation | Command | What happens |
| --- | --- | --- |
| Fresh clone (the normal setup) | `make pull-data`, then `make run` | Downloads the versioned data from the GCS bucket with DVC. Needs bucket access (see below). Each index is downloaded too once its owner has pushed it with `make push-data`: the text index's saved vectors are then loaded into your ChromaDB in seconds, and the image index is used as is. Anything not in the bucket yet is built locally (text about 6 minutes, images about 5 minutes in Docker). Steps already done skip themselves (look for `"status": "skipped"` or `"restored"` in the logs), so this is safe to rerun. After that, `make api` is enough. |
| No bucket access (graders), or a quick test | `make fixture` | Runs the whole pipeline and the API on the 50-painting fixture as `DATA_VERSION=fixture` (its own folders and Chroma collection, never `data-v1`). Downloads the 50 images on the first run. Afterwards `DATA_VERSION=fixture make api` starts just the API on it. |
| Data is built, you're working on the API or frontend | `make api` | Starts only ChromaDB, the API and the web page on the existing data. No pipeline step runs. Fastest. |
| You only want to (re)check the data and indexes | `make pipeline` | Runs the pipeline steps, skipping what's built, then stops. |
| You changed index code and need to redo the indexes | `make rebuild` | Rebuilds both indexes for `DATA_VERSION` even if they exist. The data itself is frozen: a new AIC pull or a processing change is a new version (`DATA_VERSION=data-v2 INGEST_MODE=aic DOWNLOAD_IMAGES=1 make pipeline`), never an overwrite. |

`make run`, `make api`, `make pipeline` and `make local` stop with a hint when `DATA_VERSION` isn't on this machine, instead of quietly building a fake `data-v1` out of the fixture. Building a new version from AIC on purpose passes: `DATA_VERSION=data-v2 INGEST_MODE=aic DOWNLOAD_IMAGES=1 make pipeline`.

"Built" means: `processed/<DATA_VERSION>/manifest.json` exists (ingest and preprocess), or an index's `index_meta.json` has a real status, not `"placeholder"` (index steps; for the text index, the ChromaDB collection must also hold every chunk it lists). Placeholder steps always rerun because they're cheap.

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
| Image index | `services/index_images` | Andrew | The catalog + images | `faiss.index`, `id_map.json`, `embeddings.npy`, `index_meta.json` |
| Search tools | `packages/polyhistor_search` | Kyle | The two indexes | `search_text`, `search_images`, `search_combined` |
| API, Docker, compose | `services/api`, root files | Moksha | Kyle's tools | `GET /health`, `GET /artworks/{id}`, `POST /search` |
| Web page | `services/frontend` | Moksha | The API (nginx forwards `/api/*` to it) | http://localhost:3000: brief in, painting cards out |

## Start here: where your code goes

| Who | Your job | Fill in | Test with |
| --- | --- | --- | --- |
| **Alex** | **1. The data:** 50-painting fixture; full `data-v1` (1,874 paintings). | `fetch_aic()` in `services/ingest/src/main.py`; `map_aic_record()` in `services/preprocess/src/main.py`; `services/preprocess/src/build_fixture.py` | `make fixture-local` |
| **Alex** | **2. Data versioning:** DVC + the GCS bucket, so every machine gets the same `data-v1` without rerunning the pipeline. | `services/data_versioning`; `make pull-data` / `make push-data` | A fresh clone gets `data-v1` with `make pull-data` |
| **Andrew** | **Done for `data-v1`:** every painting image embedded with OpenCLIP `ViT-B-32` (`laion2b_s34b_b79k`) into a FAISS `IndexFlatIP` (1,850 vectors; 24 images missing or unreadable are skipped and listed in `index_meta.json`). The shared CLIP helper is `packages/polyhistor_clip`. | `services/index_images/src/main.py`, `packages/polyhistor_clip` | The step alone (see [Working on your piece](#working-on-your-piece)) |
| **Benedict** | **Done for `data-v1`:** text chunks embedded with `BAAI/bge-base-en-v1.5` into ChromaDB (collection `artworks-data-v1`, 1,954 chunks). Next: where the shared Chroma server runs (see open decisions). | `services/index_text/src/main.py` | The step alone against a Chroma server (see [Working on your piece](#working-on-your-piece)) |
| **Kyle** | **All three search tools done for `data-v1`:** `search_text` (bge queries against `artworks-data-v1`, each painting's best chunk), `search_images` (CLIP text queries, or "more like this" from a painting's own vector, against Andrew's FAISS index), and `search_combined` (both, merged with `rrf_merge`); all take date filters. The RAG example (`make rag-example`, `polyhistor_search/rag_example.py`) records one full retrieval flow: text and image retrieval, the merge, and the numbered context an LLM would receive. | `packages/polyhistor_search/src/polyhistor_search/` (`text.py`, `images.py`, `combined.py`) | Through the API (see below) |
| **Moksha** | API, Docker, compose, the VM. | `services/api/src/main.py`, root files | `make api`, http://localhost:8000/docs |

Each file's docstring and `TODO` lists the steps.

### Who is waiting on whom

```
Alex's 50-painting fixture ──► Andrew (needs images) ──┐
  (real descriptions,      └──► Benedict (needs text) ──┴──► Kyle (needs both indexes) ──► real API results
   image_url filled in)
```

The fixture is 50 real paintings with descriptions and `image_url` filled in, so `make fixture-local` (or `make fixture` in Docker) gives Andrew 50 images and Benedict real text in about a minute, as `DATA_VERSION=fixture`. To rebuild it: `cd services/preprocess && uv run --env-file ../../.env python -m src.build_fixture`.

### Hand-offs between people

These formats cross from one person's code to another's. They're agreed contracts, like the shared schema: change one only after telling whoever reads it.

| From → to | What | Format |
| --- | --- | --- |
| Alex → everyone | The catalog | `artworks.parquet`, one row per `Artwork` (`polyhistor_schema.models`) |
| Andrew → Kyle | Image index | `indexes/<v>/images/faiss.index` (512-dim vectors normalized to length 1, `IndexFlatIP`, so **score = inner product = cosine similarity**, higher is better) + `id_map.json`: `{"0": "aic:20684", ...}`, FAISS row → `artwork_id` + `embeddings.npy` (the same vectors, row-aligned with `id_map.json`: "more like this" looks up a painting's own row, and later models reuse them as frozen features). Paintings without a readable image are not in the index (`skipped_ids` in `index_meta.json`). Everything here is also in `indexes/<v>/images/index_meta.json` |
| Benedict → Kyle | Text index | ChromaDB collection `CHROMA_COLLECTION` (default `artworks-<DATA_VERSION>`, e.g. `artworks-data-v1`); one entry per `DocumentChunk`: id = `chunk_id`, document = `text`, metadata = `artwork_id`, `chunk_index`, `date_start` (left out when unknown), `source_url`, `doc_type`, `license`, `embedding_model`, `dataset_version`. A painting can have several chunks (`aic:20684#0`, `#1`, ...), each starting with its header line: keep each painting's best chunk. Vectors are normalized and the collection uses cosine distance, so **score = 1 − distance**. Everything here is also in `indexes/<v>/text/index_meta.json` |
| Andrew, Benedict → Kyle | Models | Kyle embeds queries with the **same** `CLIP_MODEL` and `TEXT_EMBEDDING_MODEL` (`BAAI/bge-base-en-v1.5`, revision in `index_meta.json`). CLIP: don't load it yourself, import `embed_text(query)` / `embed_image(path_or_PIL)` from `packages/polyhistor_clip` (normalized float32 vectors, the exact model, weights revision and preprocessing the index was built with). On macOS, call `polyhistor_clip.use_one_openmp_on_macos()` first thing in any process that loads both CLIP and FAISS: their macOS wheels each bundle an OpenMP runtime, and two in one process crash (Linux and Docker don't need it). Text queries need bge's instruction in front, documents don't: `"Represent this sentence for searching relevant passages: " + query`, then `normalize_embeddings=True`. Dependencies that work with the 0.5.23 server: `chromadb-client>=0.5.23,<0.6`, which caps NumPy below 2, so also `pyarrow<26` and `posthog<6` (see `services/index_text/pyproject.toml`) |
| Kyle → Moksha | Search results | `list[Candidate]` from `search_text`, `search_images`, `search_combined`: one per painting, best first. `search_text`: score = 1 − cosine distance (about 0.3 to 0.75 in practice), `matched_text` = the painting's best chunk (it starts with the header line). `search_images`: score = cosine similarity (about 0.2 to 0.4 for a text query, 0.7 to 0.9 for "more like this"), no `matched_text`; `search_images(artwork_id=...)` gives "more like this" (not in `SearchRequest` yet) and raises `ValueError` for a painting without an image vector. `search_combined`: score is the RRF score (around 0.01 to 0.03); `found_by` lists both tools when both found it. Compare scores only within one result list. Each tool loads on its first search (text about 20 s on a laptop, images under 1 s, then milliseconds per query); `polyhistor_search.text.warm_up()` and `polyhistor_search.images.warm_up()` load them at startup instead. Reaches Chroma at `CHROMA_HOST`/`CHROMA_PORT` (default `localhost:8001`; compose sets `chromadb:8000`). A missing index raises `RuntimeError` (HTTP 500). On macOS the API must call `polyhistor_clip.use_one_openmp_on_macos()` before anything else (done at the top of `services/api/src/main.py`) |
| Every pipeline step → `make run` | "Done" marker | `manifest.json` (preprocess) or `index_meta.json` with a `status` other than `"placeholder"` (indexes; the text index also checks that its ChromaDB collection holds every chunk); this is what makes reruns skip |

## Shared contracts (read before coding)

`packages/polyhistor_schema` holds the formats everyone agrees on:

- `Artwork`: one painting in the catalog (Alex produces it)
- `DocumentChunk`: one chunk in the vector database (Benedict produces it)
- `SearchRequest`, `SearchFilters`: what the API accepts
- `Candidate`: what every search tool returns (Kyle produces it)
- `paths`: where every file lives; use these helpers, never hard-code paths
- `logging.log(step, **fields)`: one-line JSON logs stamped with the data version

`packages/polyhistor_clip` holds the pinned CLIP model and `embed_text` / `embed_image`, shared by the image index and image search so both embed exactly the same way.

**Changing a contract?** Tell the team first and get a thumbs-up. A quiet change here breaks someone else's code.

## Data layout and versioning

```
data/                                   # never committed (see .gitignore)
  raw/aic/<snapshot-date>/records.jsonl     # real pulls (DVC)
  raw/fixture/<snapshot-date>/records.jsonl # the fixture, copied by `make fixture` (never versioned)
  processed/data-v1/artworks.parquet
  processed/data-v1/images/<id>.jpg
  processed/data-v1/manifest.json       # snapshot date, counts, checksum, git commit
  indexes/data-v1/images/               # faiss.index, id_map.json, embeddings.npy, index_meta.json
  indexes/data-v1/text/                 # chunks.parquet, embeddings.npy (the saved vectors), index_meta.json
  chroma/                               # local ChromaDB server storage: not versioned, loaded from indexes/<v>/text/
  processed/fixture/, indexes/fixture/  # `make fixture`'s own version (Chroma collection artworks-fixture); never versioned
```

We pull from AIC once, freeze the result as `data-v1`, and every container reads `DATA_VERSION` from the environment and writes it into every log line. A new pull or a processing change means a new version (`data-v2`), never an overwrite. Indexes are built from one version and belong to it.

**data-v1** (pulled Oct 14, 2026): all 1,874 public-domain AIC paintings that have an image. 1,851 images (AIC refuses 23 image files), 718 with a catalog description, 1,272 with subject terms. Counts and checksum: `data/processed/data-v1/manifest.json`.

**Getting it:** `make pull-data` downloads it from `gs://polyhistor-215-project-data/dvc_store` (for that exact version, `git checkout data-v1` first). Credentials, first one found wins: the key at `../secrets/gcp-key.json`;  or your own Google login (g.harvard) (`gcloud auth application-default login`); on the GCP VM, the VM's service account (grant it Storage Object Viewer). Git tracks only the small `*.dvc` pointer files under `data/`.

**Versioning a new build:** `make push-data`, then commit the `.dvc` files it lists and tag the version (`data-v2`, ...) on `main` after the merge.

## Open decisions and who owns them

The skeleton fixes the **interfaces** (the shared schema, the paths, what each step reads and writes, the make targets). How each piece is built and hosted is its owner's call. We aim for standard practice, not shortcuts that only work because the first dataset is small, and we'll rewire the skeleton once each piece settles. Decide, then update this list and tell whoever is affected.

| Owner | Open decision | Affects |
| --- | --- | --- |
| **Alex** | **Decided: data versioning.** DVC in a container (`services/data_versioning`); private bucket `polyhistor-215-project-data`, remote `dvc_store/`. Tracks the raw snapshot and `processed/<v>/`, plus an index once its `index_meta.json` status is real (not `"placeholder"`). Access by IAM grant (Storage Object Viewer), not shared keys. | Everyone; the VM |
| **Alex** | **Decided: the real pull.** `INGEST_MODE`, `DOWNLOAD_IMAGES`, `MAX_RECORDS`, `SNAPSHOT_DATE` are in `.env.example`; `data-v1` is frozen. | Everyone downstream |
| **Benedict** | **ChromaDB as a server.** *Decided:* one collection per data version (`artworks-<DATA_VERSION>`), deleted and recreated whenever it's (re)loaded, so it never holds duplicates. **The saved vectors are the versioned artifact, Chroma is the serving copy:** a build also writes `chunks.parquet` + `embeddings.npy` to `indexes/<v>/text/` (which `make push-data` versions), and on a machine whose Chroma lacks the collection, the step loads those files instead of re-embedding (about 5 seconds instead of 6 minutes) when they match the model, revision, catalog checksum and chunk count; `FORCE_REBUILD=1` always re-embeds. *Still open:* where a shared instance runs beyond the VM's own compose service, and backups. A running API keeps its handle on the collection, so restart it after a rebuild or restore. | Kyle (search_text), Moksha (API config, VM) |
| **Benedict + Kyle** | **Decided: text embedding model** `BAAI/bge-base-en-v1.5` (768 dimensions, 512-token limit), pinned revision, baked into the `index-text` image at build time. Chunks are capped at 350 model tokens, counted with the model's own tokenizer, so nothing is silently truncated. | Both |
| **Andrew** | **Decided: CLIP model** OpenCLIP `ViT-B-32`, pretrained `laion2b_s34b_b79k` (512 dimensions), `open_clip_torch==3.3.0`, weights from `laion/CLIP-ViT-B-32-laion2B-s34B-b79K` at a pinned Hugging Face commit, all set in `packages/polyhistor_clip`. **Decided: weights in containers:** baked into the `index-images` image at build time (`HF_HOME=/opt/huggingface`, then offline). An image that searches with CLIP (the API) should do the same: `RUN python -c "from polyhistor_clip import load_model; load_model()"`. Dependencies work with NumPy 1.x (`numpy<2`, `faiss-cpu==1.15.1`, CPU-only `torch`). The built index goes into DVC with `make push-data` as designed; until it's there, a fresh machine rebuilds it (about 30 s), skipped once built for the same dataset version, model and image files. | Kyle (same model for queries), Moksha (API image) |
| **Kyle** | **Decided: loading models and indexes once, and the search package's dependencies.** Each tool loads its model and index once per process, on the first search or at startup via `text.warm_up()` / `images.warm_up()` (when is Moksha's call). Settings come from each index's `index_meta.json`: the text model, revision, collection and query instruction; for images, a check that the index was built with `polyhistor_clip`'s CLIP model. Date filters on images come from the catalog (FAISS holds no metadata) and use a FAISS `IDSelector`, so a filter never cuts the list short. Dependencies: `chromadb-client` 0.5.x, `sentence-transformers`, `polyhistor-clip`, `faiss-cpu==1.15.1`, `numpy<2`, with Benedict's pins (`pyarrow<26`, `posthog<6`). The API lists `torch` and `torchvision` directly with the CPU-only index, because uv applies a source only to direct dependencies; without it the API lock pulls the CUDA build (several GB). The API Dockerfile copies `packages/polyhistor_clip`. *Still open (Moksha):* baking the bge and CLIP weights into the API image at build time like `index-text` and `index-images` do (until then, the first searches in a new container download them). | Moksha (API image size, startup time, API Dockerfile) |
| **Moksha** | *Decided:* no mock search; the API always uses the real tools and answers 503 when an index isn't built. *Still open:* warm up models at API startup vs on the first request; catalog storage if the collection grows a lot (pandas or DuckDB instead of objects in memory); deployment on the VM. | Frontend |
| **Moksha** | **Frontend.** *Decided for MS2:* one static page (`services/frontend/public/index.html`, plain HTML and JavaScript, no build step) served by nginx on :3000, which forwards `/api/*` to the API, so the page works unchanged on a laptop and the VM. *Still open:* whether a later milestone moves to a framework (e.g. React) and who owns it. | Everyone (demo) |

## Working on your piece

1. **Branch from `main`** and open a pull request back into `main`. Keep PRs small and merge at least daily. (At the deadline we cut the `milestone2` branch from `main` and submit its commit hash.)
2. **Dependencies:** add them to **your** `pyproject.toml`, run `uv lock` in that folder (or `make lock`), and commit the `uv.lock`. **Kyle:** the API installs your package, so after adding dependencies to `packages/polyhistor_search/pyproject.toml`, also run `uv lock` in `services/api` and commit that `uv.lock` too.
3. **Test on the fixture first.** `make fixture-local` runs the pipeline on the fixture without Docker, as `DATA_VERSION=fixture`; `make local` runs it on `data-v1` once you've pulled it. Both read `.env`, and values in your shell win. One step only, on the fixture: `cd services/<yours> && DATA_VERSION=fixture uv run --env-file ../../.env python -m src.main` (drop `DATA_VERSION=fixture` for `data-v1`).
   - **Benedict:** your step needs a Chroma server. Start one with `docker compose up -d chromadb` (it listens on port 8001), then run the step alone: `cd services/index_text && CHROMA_HOST=localhost CHROMA_PORT=8001 uv run --env-file ../../.env python -m src.main`. In Docker, `docker compose up --no-deps index-text` (add `FORCE_REBUILD=1` to redo it; `--no-deps` keeps ingest and preprocess from running).
   - **Andrew:** the step needs the catalog and images (`make pull-data`, or `make fixture-local` for the fixture), then `cd services/index_images && uv run --env-file ../../.env python -m src.main` (about 20 seconds for `data-v1` on a laptop CPU). In Docker, `docker compose up --no-deps index-images` (add `FORCE_REBUILD=1` to redo it). It skips itself if `index_meta.json` says `"built"` for the same dataset version, model and image files.
   - **Kyle:** the search tools need both indexes built and ChromaDB running: `docker compose up -d chromadb`, plus `docker compose up --no-deps index-text` and `docker compose up --no-deps index-images` if they aren't built yet. Your package has no `main.py`; test it through the API: `cd services/api && uv run --env-file ../../.env uvicorn src.main:app`, then `POST /search` at http://localhost:8000/docs. **`--reload` on macOS** needs torch's OpenMP set before uvicorn starts (its reload child can't restart itself): `DYLD_LIBRARY_PATH=$(uv run python -c "import torch, pathlib; print(pathlib.Path(torch.__file__).parent / 'lib')") uv run --env-file ../../.env uvicorn src.main:app --reload --reload-dir src --reload-dir ../../packages` (the `--reload-dir`s keep it from watching `.venv`). A quick check without the server must call the macOS fix first: `cd services/api && uv run python -c "from polyhistor_clip import use_one_openmp_on_macos; use_one_openmp_on_macos(); from polyhistor_search import search_combined; print(search_combined('rainy street'))"`.
4. **Then in Docker:** `make run` (or `make rebuild` after changing a pipeline step whose output already exists).
5. **Pipeline owners:** once your step builds the real thing, write a real `status` (not `"placeholder"`) into your `index_meta.json` so reruns skip it. Ingest and preprocess skip once `manifest.json` exists.
6. **Own an open decision?** Settle it, then update [the table](#open-decisions-and-who-owns-them) in the same pull request.

All three search modes (`"text"`, `"image"`, `"combined"`) return real results.

## Make targets

| Command | What it does |
| --- | --- |
| `make run` | Build what's missing, then serve the API on :8000 |
| `make pipeline` | Data and indexes only (skips what's built) |
| `make rebuild` | Rebuild both indexes for `DATA_VERSION` (the data stays frozen) |
| `make api` | ChromaDB, the API (:8000) and the web page (:3000), no pipeline, on data already pulled or built |
| `make rag-example` | One end-to-end retrieval flow (brief → retrieved context) saved to `examples/rag_example_01.json`; `BRIEF="..." OUT=...` for more |
| `make fixture` / `make fixture-local` | Everything on the 50-painting fixture as `DATA_VERSION=fixture`, in Docker / without Docker |
| `make pull-data` / `make push-data` | Download a versioned `DATA_VERSION` from the bucket / version and upload a built one (DVC) |
| `make data-status` | Compare local data with the bucket |
| `make local` | Pipeline without Docker |
| `make lock` | Refresh every `uv.lock` |
| `make logs` | Save the last run's logs to `reports/ms2/logs/` |
| `make clean` | Delete generated data (keeps the git-tracked `.dvc` pointer files) |

## Milestone 2 checklist

- [ ] GCP VM running Docker, screenshot in `reports/ms2/`
- [ ] `make run` works from a fresh clone on the VM
- [x] Real AIC ingest and preprocess, frozen as `data-v1` (Alex)
- [x] Text chunks embedded into ChromaDB (Benedict)
- [x] CLIP vectors in FAISS (Andrew)
- [x] `search_text`, `search_images`, `search_combined` working; RAG example saved to `examples/rag_example_01.json` (`make rag-example`)
- [ ] API serving real results; logs and sample input/output in `reports/ms2/` and `examples/` (Moksha)
- [x] Minimum frontend: brief in, 10 cards out (Moksha, `services/frontend`)
- [ ] Commit hash on the `milestone2` branch submitted on Canvas by Oct 20, 10 PM ET
