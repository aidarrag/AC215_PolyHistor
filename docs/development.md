# Development

Working on one component without running everything.

## All commands

| Command | When | What it does |
| --- | --- | --- |
| `make pull-data` | On its own, rarely | Makes `data/` match the committed `.dvc` pointers: downloads what's missing, restores anything edited, does nothing if it already matches. `make run` does this first every time |
| `make run` | Any time, including a fresh clone | Pulls first (`data/` then matches the `.dvc` pointers exactly: `data-v1`, WikiArt and the tags; the first pull is about 2.6 GB), then runs every container in order. Steps whose output already exists skip themselves. Needs the gcloud login |
| `make api` | Quick restarts, or offline | Starts ChromaDB, the API and the web page on the data already on this machine; no pull, no pipeline |
| `make fixture` | Quick test, or no bucket access | Everything on the 50-painting fixture, as `DATA_VERSION=fixture` |
| `make rebuild` | After changing index code | Rebuilds both indexes for `DATA_VERSION` |
| `make pipeline` | Building a new data version | Pipeline steps only, e.g. `DATA_VERSION=data-v2 INGEST_MODE=aic DOWNLOAD_IMAGES=1 make pipeline` |
| `make push-data` | After building a new version or index | Versions it with DVC, uploads it, and prints the git commands to commit the `.dvc` files |
| `make data-status` | Checking | Compares local data with the bucket |
| `make exhibit BRIEF="..."` | Trying the agents | Every lens on one brief (or `LENSES=visual`), saved to `examples/exhibits/`. Needs `ANTHROPIC_API_KEY`; costs API credits |
| `make rag-example` | MS2 evidence | One retrieval flow, brief → retrieved context, saved to `examples/rag_example_01.json` |
| `make logs` | MS2 evidence | Saves every container's logs to `reports/ms2/logs/` |
| `make test` | Before a pull request (`make test-<service>` for one service) | Runs every service's tests inside its own container (about a minute; never touches `data/`) |
| `make eda` | Looking at the data | Profiles the raw AIC records and the WikiArt CSV into `reports/ms3/eda/eda-<v>.html` |
| `make viewer` | Looking at the data | Paintings with their LLM tags, tag versions side by side, and the EDA report, at http://localhost:8765/services/preprocess/viewer/ |
| `make tag`, `make tag-batch`, `make tag-eval` | Alex only (API credits) | Claude Haiku tags into `data/tags/`; the same through the Batch API at half price; a prompt scored on the 40-painting eval set |
| `make down` / `make clean` | Housekeeping | Stop the containers / also delete generated data (keeps the `.dvc` files) |

## After a change

Nothing rebuilds data on its own: steps skip when their output exists for `DATA_VERSION`, and they check the data, models and images, not the code. So after changing code, run what applies:

| You changed | Run |
| --- | --- |
| API, search or page code | `make api` (rebuilds those images) |
| Index code (chunking, embedding, how images are prepared) | `make rebuild`, then `make push-data` so others get the new indexes |
| Ingest or preprocess code | a new data version: `DATA_VERSION=data-v2 INGEST_MODE=aic DOWNLOAD_IMAGES=1 make pipeline`, then `make push-data` |
| Nothing; someone pushed new data | `make run` (it pulls first) |

## Workflow

1. Branch from `main`, open a pull request back into `main`. Keep pull requests small.
2. Dependencies go in **your** service's `pyproject.toml`; run `uv lock` in that folder (or `make lock` for all) and commit the `uv.lock`. Containers install exactly what the lock says (`uv sync --frozen`).
   - The API installs `packages/polyhistor_search` and `packages/polyhistor_clip`, so after changing their dependencies, also run `uv lock` in `services/api`.
3. Run `make test` (every service's `tests/`, inside its container), then try it on the fixture (`make fixture`) and on `data-v1`.
4. Changing a shared format (`packages/polyhistor_schema`, the formats in [architecture.md](architecture.md#formats-passed-between-components))? Tell whoever reads it first.

## Running one step

In Docker (the supported way; `--no-deps` stops compose from also running the steps before it):

```bash
docker compose up -d chromadb                        # index-text and the API need it
docker compose up --build --no-deps index-text       # or index-images, preprocess, ...
FORCE_REBUILD=1 docker compose up --build --no-deps index-text   # redo it even if it's built
DATA_VERSION=fixture docker compose up --build --no-deps index-text   # on the fixture
```

Outside Docker, with uv, from the service's folder (handy while editing; the containers are what count):

```bash
cd services/index_text
CHROMA_HOST=localhost CHROMA_PORT=8001 uv run --env-file ../../.env python -m src.main
```

## Testing search and the API

The API needs both indexes built and ChromaDB running. Then:

```bash
make api                                  # ChromaDB + API (:8000) + web page (:3000)
curl -X POST localhost:8000/search -H 'content-type: application/json' -d '{"query": "rainy Paris street"}'
make rag-example                          # one full retrieval flow, saved to examples/
```

The interactive docs at http://localhost:8000/docs have ready-made example requests. After a rebuild or restore of the text index, restart the API (`docker compose restart api`): it keeps its connection to the old collection.

## macOS note (running outside Docker only)

The macOS builds of PyTorch and FAISS each ship their own copy of the OpenMP threading library, and a process that loads both crashes. `polyhistor_clip.use_one_openmp_on_macos()` restarts the process once so they share one; the API, the image index and the retrieval example call it first thing. In Docker (Linux) it does nothing.

## The fixture

`fixtures/artworks_sample.jsonl` holds 50 real AIC paintings already in `Artwork` shape, chosen by `services/preprocess/src/build_fixture.py` (anchor paintings the demos use, spread across dates). To regenerate it:

```bash
cd services/preprocess && uv run --env-file ../../.env python -m src.build_fixture
```

`make fixture` builds it as its own version (`fixture`): raw snapshot in `data/raw/fixture/`, everything else in `processed/fixture/` and `indexes/fixture/`, Chroma collection `artworks-fixture`.

## Building and versioning a new dataset

```bash
DATA_VERSION=data-v2 INGEST_MODE=aic DOWNLOAD_IMAGES=1 make pipeline   # pull, process, index (about an hour)
DATA_VERSION=data-v2 make push-data                                    # upload; prints the git steps
git add data .dvc && git commit -m "Version data-v2 with DVC"          # then a pull request
git tag -a data-v2 -m data-v2 && git push origin data-v2               # on main, after the merge
```

Pushing needs write access to the bucket.

## Tests

Each service has a `tests/` folder (shared packages too). `make test` runs them all, and `make test-<service>` one (`test-ingest`, `test-preprocess`, `test-index-images`, `test-index-text`, `test-api`, `test-mcp`, `test-agent`), each inside its own container: the tests are mounted at run time rather than baked into the images, and pytest is added on the fly (`uv run --with pytest`), so images and lockfiles don't change. Tests work in temporary folders and never touch `data/`, the network, ChromaDB or the models; the agent's tests use a fake Claude, so they cost nothing.

| Where | Covers |
| --- | --- |
| `services/ingest/tests` | the AIC query (description passes, keyset pagination), fixture mode, the fixture/real-version guard, skipping a built version |
| `services/preprocess/tests` | HTML cleaning, AIC record → `Artwork`, building a catalog and manifest, the guard |
| `services/index_images/tests` | the checks that stop a bad index (no images, too many missing, unnormalized vectors), the image fingerprint |
| `services/index_text/tests` | the document template, chunking (header, limit, overlap), chunk metadata, when saved vectors may be reused |
| `services/api/tests` | every endpoint, request validation (422), 503 without indexes, image serving |
| `packages/*/tests` | reciprocal rank fusion, `Artwork.from_row`, paths, the guard |
