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
| `make check` | Optional, before pushing | Everything CI checks, in order: `make lint`, then `make test`. CI runs the same on every push, so this only gets you the answer sooner |
| `make lint` / `make format` | Before committing | Checks the Python (ruff), the Dockerfiles (hadolint) and the CI workflows (actionlint), each from a pinned image / fixes the format and what ruff can fix safely |
| `make hook` | Once per clone (needs uv) | Installs the git hook: ruff and small file checks before every commit. Git never installs hooks from a clone, so each person runs this once |
| `make test-system` | Optional; CI runs it | The whole app on the fixture with fake lenses, then the system tests (several minutes; leaves the app running, `make down` stops it) |
| `make test` | Before a pull request (`make test-<service>` for one service) | Runs every service's unit and integration tests inside its own container, with coverage (a few minutes; never touches `data/`) |
| `make kind-up`, `make kind-deploy`, `make kind-down` | Running the app on Kubernetes on your laptop | A three-node kind cluster, the three images built and loaded into it, the app on http://localhost:3100 with fake lenses (`REAL=1` for real ones); `make kind-load` sends searches, `make k8s-shell` opens kubectl. Needs only Docker and `data-v2` on disk: [deploy/k8s](../deploy/k8s/README.md) |
| `make gke-setup`, `make gke-up`, `make gke-deploy`, `make gke-down` | Running the app on Kubernetes on Google Cloud | log in once with `gcloud auth application-default login`; `gke-setup` once per project (APIs, the address, what the nodes' account may do); `gke-up` creates the GKE cluster with Pulumi; `gke-deploy` builds, pushes and starts the app and prints its address (`REAL=1`, `NO_BUILD=1`); `gke-down` deletes the cluster. Costs about $0.25 an hour while up: [deploy/k8s](../deploy/k8s/README.md#on-google-cloud-gke) |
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

## Checks, tests and CI

One gate, run in three places: `make check` in your terminal, the git hook (its fast part) before each commit, and
GitHub Actions ([.github/workflows/ci.yml](../.github/workflows/ci.yml)) on every pull request and after every merge
to `main`. It is the course's pattern (Lecture 9, and the cheese-app CI of Lecture 21).

### The workflow: branch, draft PR, merge (GitHub Flow)

```bash
git checkout main && git pull                  # start from the latest main
git checkout -b <you>/<feature>                # one branch per feature or fix
# ...first change...
git add -A && git commit -m "..."              # the hook formats and lints the commit
git push -u origin <you>/<feature>
gh pr create --draft                           # once; GitHub needs one commit on the branch first
```

Then repeat **edit → `make test-<service>` → commit → `git push`**. You always push to the branch; the PR follows it.
Mark the PR **Ready for review** when CI is green, and merge.

**What runs when**

| You do | What runs | What it tests |
| --- | --- | --- |
| `git commit` | the pre-commit hook (after `make hook` once): ruff format and check, file checks, no `.env` | the files you staged; a failure refuses the commit |
| `git push`, no PR yet | nothing on GitHub (open a draft PR, or "Run workflow" in the Actions tab) | |
| open a PR, or push to its branch | the whole CI (about 15 min); a newer push cancels the older run | `main` as it is now **with your branch merged in**: what `main` would become |
| merge | branch protection: allowed only with **CI summary** green and the branch up to date with `main` | |
| after the merge | the whole CI on `main` | `main` itself |
| merge with `/deploy-app` in the merge commit's message (or Actions > Deploy app > Run workflow) | CI again, then the deploy to the GKE cluster ([deploy-app.yml](../.github/workflows/deploy-app.yml)) | `main`, then the app on GKE: [continuous deployment](../deploy/k8s/README.md#continuous-deployment-cd) |

CI runs *after* a push, so a push never fails because of it: the PR shows a red ✗ and GitHub notifies you. Broken code
on your own branch is fine; the merge button is the gate that keeps it out of `main`.

**What the PR page tells you, and what to do**

| The PR says | Meaning | Do |
| --- | --- | --- |
| ✅ checks passed, no conflicts | ready | Ready for review, then merge |
| ❌ a check failed | your bug, or your change clashes with something merged to `main` since | open the job's **Details**, fix, `make test-<service>`, commit, push |
| out-of-date, with **Update branch** | `main` moved, no overlapping edits | click it (it merges `main` into your branch on GitHub and CI reruns), then `git pull` on your laptop |
| **has conflicts** | you and `main` edited the same lines | `git pull origin main`, fix the files between the `<<<<<<<` and `>>>>>>>` markers (usually keep both changes), `make test-<service>`, `git add`, `git commit`, push |

Merge `main` into your branch every day or two (`git pull origin main`): small conflicts instead of big ones.

**Branch protection** (repository admin, once): Settings → Branches → add a rule for `main`: require a pull request
before merging (0 approvals); require status checks to pass, with **CI summary**; require branches to be up to date
before merging; do not allow bypassing the above settings ("Include administrators"). Then nobody, admins included,
can push to `main` directly: every change reaches it through a PR with green CI.

### The checks

| Check | Tool | Command | In the hook | In CI |
| --- | --- | --- | --- | --- |
| Python format and rules | ruff ([ruff.toml](../ruff.toml)) | `make lint` (`make format` fixes) | yes | job `lint` |
| Dockerfiles | hadolint ([.hadolint.yaml](../.hadolint.yaml)) | `make lint` | no | job `lint` |
| CI workflows | actionlint | `make lint` | no | job `lint` |
| Whitespace, YAML, large files, no `.env` | pre-commit-hooks ([.pre-commit-config.yaml](../.pre-commit-config.yaml)) | `make hook` | yes | no |
| Unit and integration tests, with coverage | pytest, pytest-cov | `make test`, `make test-<service>` | no: Docker and minutes | job `test`, one per service |
| The page's logic, and JavaScript rules | node's test runner (`node --test`), ESLint ([eslint.config.mjs](../services/frontend/eslint.config.mjs)) | `make test-frontend` | no | job `test` (frontend) |
| The frontend image | docker build | | no | job `build` |
| System tests: the whole app on the fixture | pytest, marked `system` | `make test-system` | no | job `system` |

The CI summary job fails if any job failed: it is the check to require before merging to `main`.

**Kinds of tests.** Unit: one function. Integration: several of our parts together, with stand-ins for what is
outside (a temporary three-painting catalog for the API, a five-painting FAISS index with a fake CLIP encoder for
image search, a fake Claude and fake tools for the agents). Both are
hermetic (no network, data, ChromaDB, models or key), so they run on every commit. System: the whole program with its
real parts; they need the running app, so they carry the `system` marker and `make test` leaves them out
(`-m "not system"`). `make test-system` starts every container on the committed 50-painting fixture with fake lenses
(no key, no cost), waits for the API, and runs them: the API's live tests (`services/api/tests/test_live.py`,
which include search quality: on the fixture, text and image search must each find the painting a query describes
in other words, in the top 5) and the
user's flows through the page's nginx (`tests/system/test_app.py`: the page and the API behind it, a search, a brief
becoming an exhibit of catalog paintings, and the error states: an unknown job, a bad request, refine without a key).
They download the fixture's images, so they are not hermetic: CI runs them as their own job. The same live API tests
run against the deployed service with `API_URL=... make test-api-live`.

**Coverage.** Every `make test-<service>` measures the service's own code (`src/`, and the shared packages for the
API), lists the lines no test runs, writes `coverage/<service>.xml` and `coverage/<service>-html/index.html`, and fails
below the service's floor: 50% (the API, the agents, preprocess). A service well above 50% has its floor just under
its level, so coverage can't fall (ingest 90, index-images 95, polyhistor_clip 90, index-text 75, describe 95, tag 52).
The data-versioning tests (a bash script) and the frontend's (JavaScript) run without a coverage figure. CI shows each
service's coverage in the run's summary and keeps the reports as artifacts (`coverage-<service>`).

**Adding tests.** Put them in your service's `tests/`; `make test-<service>` and CI pick them up. Mark anything that
needs the network, real data, a model or a key `@pytest.mark.system`. A new service needs a `test-<service>` target in
the Makefile and its name in the matrix of `ci.yml`.

### What each test folder covers

Each service has a `tests/` folder (shared packages too). `make test` runs them all, and `make test-<service>` one (`test-ingest`, `test-preprocess`, `test-index-images`, `test-polyhistor-clip`, `test-index-text`, `test-api`, `test-agent`, `test-describe`, `test-tag`, `test-data-versioning`, `test-frontend`), each inside its own container: the tests are mounted at run time rather than baked into the images, and pytest is added on the fly (`uv run --with pytest`), so images and lockfiles don't change. Tests work in temporary folders and never touch `data/`, the network, ChromaDB or the models; the agent's tests use a fake Claude, so they cost nothing.

| Where | Covers |
| --- | --- |
| `services/ingest/tests` | the AIC query (description passes, keyset pagination), fixture mode, the fixture/real-version guard, skipping a built version |
| `services/preprocess/tests` | HTML cleaning, AIC record → `Artwork`, building a catalog and manifest, the guard |
| `services/index_images/tests` | the checks that stop a bad index (no images, too many missing, unnormalized vectors, a vector per id), the image fingerprint, the `CLIP_MODEL` setting, reading images in batches and skipping missing or broken ones, writing the three files row for row, when an existing index is reused, the whole step on a 3-painting catalog (build, skip, `FORCE_REBUILD`) with a fake CLIP |
| `packages/polyhistor_clip/tests` (`make test-polyhistor-clip`, in the index-images container) | normalized vectors, the image and text helpers with a fake model, `model_info`, the macOS OpenMP restart; one `system` test loads the real model (`ARGS="-m system --no-cov"`) |
| `services/index_text/tests` | the document template, chunking (header, limit, overlap), chunk metadata, when saved vectors may be reused |
| `services/api/tests` | every endpoint, request validation (422), 503 without indexes, image serving |
| `services/describe/tests` (`make test-describe`, in the preprocess container: MLX installs only on Apple Silicon) | the stratified sample (share, floor, seed, shuffle), the prompt details, resuming after a stop or a half-written line, image loading, dry runs and whole runs with a fake `mlx_vlm` (records, resume, a missing image, Ctrl+C), every tidy fix and that tidying twice changes nothing; one `system` test loads the real model |
| `services/agent/tests` | the lens loop (tools, submission, caps, cut replies, forced turns, caching), the orchestrator, the curator's checks and fallback, refine, background jobs, the tools against a fake API |
| `services/tag/tests` | prompt versions and their strict schema (vocabularies as enums), cleaning a reply (lowercase, duplicates, caps, aliases, values off the vocabulary), loading the AIC and WikiArt inputs, the request (each image before its metadata, an unreadable image left out), a reply cut at `max_tokens`, whole runs with a fake Claude (a rerun skips what is tagged, twenty per request without images, a failed request, `--limit`), the stratified eval sample and the eval metrics (accuracy, consistency, cost) |
| `services/data_versioning/tests` | `dvc_tool.sh` on a throwaway git repo with a fake `dvc`: the first-run setup, credentials, an unknown command, a folder that is not a git repo, push (refuses a version that is not built; tracks the raw sources, the version, the tags and only real indexes) and pull (refuses when nothing is versioned; downloads what the pointers say). Bash, so no coverage figure |
| `services/frontend/tests` (`make test-frontend`, in a node container) | `js/model.js` with node's test runner: a link's support (grounded, web, inferred), the year in a date, the lens palette, building the graph's model from a response (a band per lens, themes, relevance, edges, pairs, the curator's sections) and an empty response; then ESLint on every module. The page's flows are in the system tests |
| `packages/polyhistor_search/tests` (in `make test-api`) | image search on a five-painting FAISS index with a fake CLIP encoder (ranking, more like this, date filters applied before the search, the index checks); text search with a fake model and collection (the query instruction, three chunks per painting wanted, the best chunk per painting, Chroma's filter syntax) and on saved vectors in memory; reciprocal rank fusion and `search_combined` |
| `packages/polyhistor_schema/tests` (in `make test-api`) | `Artwork.from_row`, paths, the guard, the log line |
