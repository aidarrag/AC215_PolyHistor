# PolyHistor

An AI assistant for art curators.

Write a thematic prompt, such as *the modern city, 1860–1930*, and PolyHistor's agents will retrieve paintings and conceptual relationships (visual, artist, historical, literary) while a curator agent merges them into an exhibit. Then, explore the concept graph of paintings.

The collection is the Art Institute of Chicago's public-domain paintings plus, 10,660 WikiArt paintings with generated descriptions. Search runs two ways at once: **by text**, comparing the brief with each painting's associated text embeddings, and **by image**, through CLIP.

![The concept-graph page: the brief, the exhibit, and the graph of themes by lens with the paintings inside](reports/ms3/frontend/01-generate-review.png)

![A locked theme and a selected painting: every lens's explanation and the kind of evidence behind it](reports/ms3/frontend/02-locked-theme-selected-painting.png)

## Quick start

**Quickest: no edits, no credentials, no key.** With [Docker Desktop](https://www.docker.com/products/docker-desktop/) running, `make fixture` runs the whole app on 50 paintings committed in the repo, with the lens agents answering from a pre-computed fixture. Open **http://localhost:3000** once it's up.

**The real run** (the full collection and the real agents) needs, in addition, the [gcloud CLI](https://cloud.google.com/sdk/docs/install) with read access to the bucket and an Anthropic API key:

```bash
cp .env.example .env                       # then put your ANTHROPIC_API_KEY in it
gcloud auth application-default login      # once: lets the data-versioning container read the bucket
make run                                   # makes data/ match the versioned data (pulls from the bucket; ~3 GB the first time), runs every container, starts the app
```

Open **http://localhost:3000**, type a brief, and generate an exhibit. The lens agents run for real on Claude (a few cents to ~$0.50 per brief). Without a key, set `AGENT_FAKE=1` in `.env`: every lens answers from a fixture in under a second, for free. To test lenses seperately, set `AGENT_FAKE` to the lenses that should be served from a pre-computed framework (e.g. `AGENT_FAKE=visual,historical,literary` runs only the artist lens, a few cents to ~$0.50 per full brief on Sonnet). The API's interactive docs are at http://localhost:8000/docs; the agents' at http://localhost:8002/docs.

Every other command is in [docs/development.md](docs/development.md#all-commands).

## Usage

Open the page (**http://localhost:3000** after `make run` or `make fixture`, or the cluster's address), type a brief and press **Generate**. Some briefs to try:

- The modern city, 1860–1930
- Water and light: rivers, harbours and the sea
- Suprematists and their literary companions – marketplace of ideas
- 19th-century German development and culture

The page is meant to explain itself. A few things worth knowing:

- **Click a painting**, on the map or in the strip along the bottom, to learn more about it and see its connections: what each lens found in it and the paintings it pairs with.
- **Swap** and **Remove**, in the painting's panel, replace a painting or take it out of the exhibit. **Keep** holds a painting in place through later changes.
- **To rework the same exhibit**, type what to change in the box at the bottom of the panel (for example "drop the war idea, more Dutch painters") and press **Refine**. Only the curator runs again, on the research the lenses already did.

## Build Pipeline

```
                full pipeline runs once per data version                                  app remains on
AIC API ──► ingest ─► preprocess ─┬─► index-images (CLIP ─► FAISS) ──────┐
WikiArt + desc-v1 ──┘             └─► index-text (bge ─► ChromaDB) ───────┴─► api (:8000) ◄── agent (:8002) ◄── frontend (:3000)
            data versioned with DVC in a GCS bucket: make pull-data / make push-data        Claude ─┘
            deployed: the api on Cloud Run, reading a data release from the bucket (deploy/)
```

Each step is its own container with a `Dockerfile` and a README; the Python ones also have a uv-managed `pyproject.toml` with a committed `uv.lock`, and tests (`make test`). `docker-compose.yml` runs them in order.

| Container | Does | Details |
| --- | --- | --- |
| ingest | Pulls public-domain paintings from the AIC API | [services/ingest](services/ingest/README.md) |
| preprocess | Builds the catalog (one record per painting) and downloads the images | [services/preprocess](services/preprocess/README.md) |
| index-images | Embeds every image with CLIP into a FAISS index | [services/index_images](services/index_images/README.md) |
| index-text | Chunks and embeds the catalog text into ChromaDB | [services/index_text](services/index_text/README.md) |
| api | FastAPI: searches both indexes and merges the results; serves records, tags and images. Also the Cloud Run service | [services/api](services/api/README.md) |
| agent | The lens sub-agents, their tools, and the curator: a brief in, a concept graph and an exhibit out. `AGENT_FAKE` for fake lenses | [services/agent](services/agent/README.md) |
| frontend | The concept-graph web page (nginx; `/api/*` and `/agent/*` forwarded to the containers or to a deployed API) | [services/frontend](services/frontend/README.md) |
| data-versioning | DVC: pushes and pulls versioned data to the bucket | [services/data_versioning](services/data_versioning/README.md) |
| tag | LLM tags for every painting (Claude Haiku): object type, subjects, themes, mood, period, place, context.| [services/tag](services/tag/src/main.py) |
| describe | Generated descriptions for WikiArt paintings (Gemma 4, locally on a Mac; not a container) | [services/describe](services/describe/README.md) |
| explore | `make eda` (a profile of the raw data) and `make viewer` (paintings with their tags, on localhost:8765) | [viewer](services/preprocess/viewer/README.md) |

Code shared between containers (data formats, file paths, logging, the search tools, the CLIP model) is in [packages/](packages/README.md). How everything connects: [docs/architecture.md](docs/architecture.md).

## Agent Layer

[wireframe 1](docs/mockup.md): a brief explored through several concepts at once

```
brief ─► lens sub-agents, in parallel (visual · artist · historical · literary · …)
           each: brief → its own themes → several searches per theme → judges the results, re-queries if weak
           returns: themes, candidate paintings, and an explanation for each, with the evidence behind it
      ─► orchestrator: merges the candidate pools, builds the graph (themes ↔ paintings), picks the final 10
```

- **Sub-agents** take the brief, come up with themes in their lens (e.g. "Haussmann's boulevards", "Gaslight"), and search for each theme several times. Their tools: the existing text and image search, each painting's catalog description and LLM tags (themes, subjects, context, period, place), and a web-search tool for more context on a painting (Kyle). Every sub-agent returns the same format, so the orchestrator treats them alike and new lenses can be added.
- **The orchestrator** joins their work into one graph, then one curator call reads all of it (and looks at every painting), finds the connections across lenses, organises the exhibit into 3-5 sections (ideas that combine the lenses), picks the paintings for each with a role and a reason, and adds pairs: paintings that say something together. The page shows it by section and lets the curator swap any painting. Details: [services/agent](services/agent/README.md#the-orchestrator).
- **Built so far** (the skeleton): four lenses (visual, artist and artist relations, historical context, subjects and literary references), each a prompt file; the tools (Python functions in the agent that call the API); the shared format in `polyhistor_schema`; a placeholder orchestrator. Try it with `make exhibit BRIEF="..."` (needs `ANTHROPIC_API_KEY`). Details: [services/agent](services/agent/README.md).

### Code Components

| Piece | Owner | Where | Status |
| --- | --- | --- | --- |
| Visual lens | Andrew | [services/agent/src/prompts/visual.md](services/agent/src/prompts/visual.md) | A first-draft prompt |
| Artist and artist relations lens | Moksha | [services/agent/src/prompts/artist.md](services/agent/src/prompts/artist.md) | A first-draft prompt |
| Historical context lens | Kyle | [services/agent/src/prompts/historical.md](services/agent/src/prompts/historical.md) | A first-draft prompt |
| Subjects and literary references lens | Benedict | [services/agent/src/prompts/literary.md](services/agent/src/prompts/literary.md) | A first-draft prompt |
| Rules shared by every lens (evidence kinds, output) | Moksha; changes agreed with the lens owners | [services/agent/src/prompts/common.md](services/agent/src/prompts/common.md) | Done |
| Orchestrator: the curator (sections, picks, pairs), the fallback rule | Moksha | [orchestrator.py](services/agent/src/orchestrator.py), [curator.py](services/agent/src/curator.py), [selection.py](services/agent/src/selection.py) | Done (v1); evaluation next |
| Pair types of each lens | each lens owner | the "**Pair types**" paragraph at the end of the lens's prompt file | A first list by Moksha |
| Web search for the agents | Kyle | `search_wikipedia` in [services/agent/src/tools.py](services/agent/src/tools.py) | Done: Wikipedia; Anthropic's own (`AGENT_WEB_SEARCH=1`) if it falls short |
| Any other tool the agents need | whoever needs it | one `@tool` function per tool in [services/agent/src/tools.py](services/agent/src/tools.py); its API endpoint in [services/api/src/main.py](services/api/src/main.py) | Search, lookups, a painting in full, similar |
| Generated descriptions for WikiArt | Kyle | [services/describe](services/describe/README.md): Gemma 4, locally, 10% of each style | Done: `desc-v1`, 10,660 paintings across 137 styles |
| `data-v2` (AIC + WikiArt) catalog and indexes | Alex (catalog), Andrew (image index), Benedict (text index) | [services/preprocess](services/preprocess/README.md), [services/index_images](services/index_images/README.md), [services/index_text](services/index_text/README.md) | Built: 12,534 paintings; `WIKIART_SOURCE=described`. Open: a tags passage in the text index for WikiArt rows (Benedict); `common.md` still describes an AIC-only collection (Moksha) |
| Evaluating exhibits (briefs with expected paintings, an LLM judge) | TBD | a new `services/agent/eval/` | Not built |
| The shared format (Theme, PaintingLink, LensResult, …) | Moksha; change only after telling everyone | [packages/polyhistor_schema/.../models.py](packages/polyhistor_schema/src/polyhistor_schema/models.py) | Done |
| The concept-graph web page | Alex | [services/frontend](services/frontend/README.md) (calls `/agent/exhibits`) | Built: brief → exhibit grid, the graph (themes by lens, grounded/inferred edges), each lens's reasoning and evidence, replace/add/remove; saving needs accounts (MS4) |
| Fake lenses, so the app runs with no key (`AGENT_FAKE`) | Alex | [services/agent/src/fake.py](services/agent/src/fake.py), [fixtures/lenses_fake.json](services/agent/fixtures/lenses_fake.json) | Built: all lenses or a list of them |
- **Evidence:** each link between a painting and a theme records where its support comes from: the catalog text or tags (grounded), a web source, or only the image or the model's own knowledge (inferred). These become the solid and dashed lines in the wireframe.

## Data

Versions are frozen: new data becomes a new version, never an overwrite. DVC stores every version in `gs://polyhistor-215-project-data/dvc_store`, and git holds small `.dvc` pointer files, so a commit always identifies exactly one dataset. Every container logs the data version it used; `DATA_VERSION` in `.env` picks the one the app serves.

**data-v1** (Oct 14, 2026): all 1,874 public-domain AIC paintings with an image (1,851 image files; AIC refuses 23).

**data-v2** (Nov 9, 2026): data-v1 plus the 10,660 WikiArt paintings that have a generated description (`desc-v1`): 12,534 paintings, 12,511 images, both indexes rebuilt (12,613 text chunks). A WikiArt row carries its title, artist, year, style, the genre as a subject term, the description with `description_source: "generated"`, and a `rights_status` that says "public domain by date" only for works before 1930 (5,634) and "unclear (may be in copyright)" for the rest (5,026), which is what a public showcase should filter on. Built with `DATA_VERSION=data-v2 INGEST_MODE=aic DOWNLOAD_IMAGES=1 WIKIART_SOURCE=described make pipeline` ([services/preprocess](services/preprocess/README.md)). Released to the bucket as plain files for the deployed API (`make release-data`).

**WikiArt raw**: 103,250 paintings with metadata and images from Painter by Numbers (`data/raw/wikiart/`, 2.4 GB). The ~92,600 without a description are not in a catalog yet; they become `data-v3` as the descriptions grow.

**Generated descriptions** (`desc-v1`, Kyle): one paragraph for 10,660 WikiArt paintings, 10% of every style, written locally by Gemma 4 from the image and metadata ([services/describe](services/describe/README.md)). Separate versioned folder (`data/descriptions/`); coverage grows by re-running with a larger `--fraction`.

**LLM tags** (`tags-v2c`, Alex): object type, subjects, themes, mood, period, place and context for all 1,874 AIC and 103,250 WikiArt paintings (`data/tags/`, Claude Haiku). Prompts are versioned files in `services/tag/prompts/`, scored on a 40-painting eval set ([reports/ms3/tagging-eval/](reports/ms3/tagging-eval/summary.md)).

All of it is versioned with DVC and comes with `make run` (or `make pull-data`).

## Deployment

The API runs on **Cloud Run** as `polyhistor-api`: the same image as `make run`, with the bucket mounted as its data folder (`DATA_DIR=/bucket/releases/<version>`) and the text index searched in memory from the saved vectors (`CHROMA_MODE=embedded`), since there is no ChromaDB container there. It scales to zero between requests (a cold start loads CLIP, bge and the vectors, 10–20 s), caps at three instances, and logs every step as structured JSON to Cloud Logging. Three scripts in [deploy/](deploy/README.md), with their settings in `.env`:

```bash
make cloud-setup                            # once per GCP project (idempotent): APIs, Artifact Registry, the runtime service account, deployer roles
DATA_VERSION=data-v2 make release-data      # once per data version: a plain copy of the version to gs://<bucket>/releases/<version>/
DATA_VERSION=data-v2 make deploy-api        # after every code change: build for linux/amd64, push, deploy, smoke test
API_URL=https://<service url> make test-api-live    # services/api/tests/test_live.py against the deployed service
```

The page and the agents then run anywhere against it (`API_UPSTREAM` for nginx, `API_URL` for the agents' tools; see [services/frontend](services/frontend/README.md)). The agent service is not deployed publicly: every call to it spends Claude credits, so it stays behind IAM when it moves to the cloud (MS5). The service is deleted between demos; `bash deploy/cloudrun-deploy.sh --no-build` brings it back from the pushed image in about a minute.

**Kubernetes** (Milestone 5, in progress; Kyle): the same three containers on a cluster. On a laptop it needs only Docker and `data-v2` on disk. On Google Cloud it is a GKE cluster made with Pulumi, with the bucket mounted read-only and a public address; it ran there on 9 December 2026 and is deleted between uses. Manifests, scripts, the scaling commands and what we measured: [deploy/k8s](deploy/k8s/README.md).

```bash
make kind-up        # a three-node cluster on this laptop (kind)
make kind-deploy    # build the images, load them, start the app: http://localhost:3100 (fake lenses; REAL=1 for real ones)
make k8s-shell      # kubectl, e.g. kubectl scale deployment api --replicas=3
make kind-down      # delete the cluster

make gke-setup      # once per GCP project: APIs, registry, the address, what the nodes' account may do
make gke-up         # the GKE cluster, with Pulumi (about 12 minutes; about $0.25 an hour until gke-down)
make gke-deploy     # build and push the images, start the app, print its public address
make gke-down       # delete the cluster; the address, the images and the bucket stay
```

**Continuous deployment** (Moksha): a commit on `main` with `/deploy-app` in its message (or **Actions > Deploy app > Run workflow**) runs CI and then `make gke-deploy` on GitHub's runner, as the `github-deployer` service account: the course's cheese-app-v4 pattern ([.github/workflows/deploy-app.yml](.github/workflows/deploy-app.yml), [how it works](deploy/k8s/README.md#continuous-deployment-cd)). Every merge runs CI; deploying waits for the phrase because the cluster is up only around demos, so an automatic deploy would fail whenever it's down ([why](deploy/k8s/README.md#continuous-deployment-cd)).

## Known issues and limitations

- **Text overlaps on some screen sizes.** In a small or narrow window a few labels on the page overlap. The page is laid out for one laptop or desktop screen.
- **No layout for phones.** There is no mobile version of the page.
- **An exhibit can take several minutes on GKE.** In our tests on the cluster with the Gemini models (13 December 2026), a brief took from about 1.5 to 7 minutes, most of it the curator's call. Right after a deploy the API also needs a few minutes to load its models before it answers.
- **The cheaper models fail more often.** To save Anthropic credits, the agents on GKE can run on Gemini instead of Claude (`make agent-gemini`). The curator is then more likely to fail: its answer is cut short or breaks its own rules. The exhibit still appears, chosen by a ranking rule, but without the curator's sections and argument. What we measured, and the settings that help: [deploy/k8s/README.md](deploy/k8s/README.md#gemini-for-testing-no-anthropic-credits).
- **No retraining workflow.** PolyHistor trains no model of its own: search uses pretrained models (CLIP and bge) and the agents use Claude or Gemini, on a fixed, versioned collection (`data-v2`). There is no new data to train or run on for now, so nothing retrains automatically. What is automatic: every pull request rebuilds the pipeline on the 50-painting fixture and runs the search-quality tests, and a deploy runs only after that CI passes.
- **The cluster's own limits** (one agent pod, so an exhibit in progress is lost when that pod restarts; HTTP only; a cluster that is deleted between uses, so the public address answers only while it is up): [deploy/k8s/README.md](deploy/k8s/README.md#known-limits).

## CI, tests and coverage

Every pull request, and every merge to `main`, runs the gate on GitHub Actions ([.github/workflows/ci.yml](.github/workflows/ci.yml)): ruff, hadolint and actionlint, every service's tests in its own container with coverage, a build of the images without tests, and the system tests on the whole app. A pull request is tested as it would be merged: the current `main` with your branch merged in. How it all works, and how to add tests: [docs/development.md](docs/development.md#checks-tests-and-ci).

**How we work (GitHub Flow).** Branch from an up-to-date `main`, make your first commit, push, and open a **draft PR** right away (`gh pr create --draft`): from then on every push to your branch runs CI on the PR (a push without a PR runs nothing). When CI is green, mark it ready and merge. If the PR says *out-of-date*, click **Update branch**; if it says *has conflicts*, run `git pull origin main`, fix the marked lines, commit and push. The full walkthrough, with what each PR state means: [the workflow](docs/development.md#the-workflow-branch-draft-pr-merge-github-flow).

You don't need to run the tests yourself before a pull request: CI runs them on every push to the PR and shows the result there. To get the answer before you push, run `make test-<service>` for one service, or `make check` for everything (slow: it builds every image).

**Coverage today, and the floor CI enforces** (MS5 asks for at least 70%; every service's floor is 70 or above). When you raise a service's coverage, raise its floor in the Makefile (`$(call COV,<service>,<floor>)`) to just under the new figure:

| Service | Coverage | Floor | Owner | To do |
| --- | --- | --- | --- | --- |
| agent | 89% | 70 | Moksha | more tests of the endpoints and the CLI; a system test of a real lens |
| api (+ shared packages) | 89% | 70 | Moksha (search package: Kyle) | |
| index-images | 99% | 95 | Andrew | |
| polyhistor_clip (in the index-images container) | 93% | 90 | Andrew | |
| preprocess | 93% | 90 | Alex | |
| index-text | 80% | 75 | Benedict | the rest needs the bge model: system tests of token counting, embedding and a full rebuild |
| ingest | 97% | 90 | Alex | |
| tag | 76% | 73 | Alex | |
| data_versioning (bash; tests, no coverage figure) | — | — | Alex | |
| frontend (`node --test` on `js/model.js`, ESLint; the e2e flow is in the system job) | — | — | Alex | |
| describe (in the preprocess container) | 99% | 95 | Kyle | the real model runs only in one `system` test, by hand on a Mac |

**What no test runs** (from the coverage reports of CI on `main`, 14 December 2026). Every service has tests; these are the modules and functions they do not reach:

| Service | Modules mostly untested | Functions no test runs |
| --- | --- | --- |
| agent | `cli.py` (0%: the command-line runner behind `make exhibit`); `main.py` (77%) | `cli.main`, `main.start_refine` (the refine endpoint), `tools.similar_paintings`, `tools.Tools.connect`, `fake.fixture_lenses`, `lens.LensFailed.__init__`; `main.exhibits` is under half run |
| api (+ shared packages) | `polyhistor_search/rag_example.py` (0%: the MS2 retrieval example, a script) | `rag_example.main`; in `polyhistor_schema`: `paths.force_rebuild`, `paths.raw_dir`, `paths.manifest_path`, `paths.fixtures_path`, `models.PaintingLink.support` |
| tag | `evaluate.py` (46%: the tag evaluation, run by hand with a key) | in `evaluate.py`: `main`, `load_cases`, `load_variants`, `run_once`, `run_variant`, `read_jsonl`, `report`, `short`, `write_summary`, `write_detail` |
| index-text | — | `token_counter`, `embed_and_store` (both need the bge model); `main` is under half run |
| polyhistor_clip | — | `load_model` (needs the CLIP weights) |
| preprocess | — | `build_fixture.client` |
| describe, index-images, ingest | — | none: every function is run by at least one test |

No coverage figure at all: the page's `app.js`, `map.js`, `welcome.js` and `data-service.js`, which no test runs (only `model.js` has unit tests; ESLint checks all five, and the system tests call the page's server as the page does but do not run its JavaScript); `data_versioning` (a bash tool: tests, no figure); and the deploy scripts and the Pulumi program under `deploy/`, which have no automated tests and were run by hand, with their logs under `reports/`. Tests marked `system` (they need the network, a model or a key) are left out of these figures.

**System tests** run in CI's `system` job (`make test-system`: the whole app on the fixture with fake lenses, a brief through the page to an exhibit). Add a flow of yours to [tests/system/test_app.py](tests/system/test_app.py).

## MS5 evidence

- **Demo video:** [PolyHistor demo video](https://drive.google.com/file/d/1d2IrjXzSqqtKykzifYQzb6vl8OlEoX0Z/view) (on Google Drive; it opens without signing in)
- **Blog post:** [PolyHistor on the AC215 projects site](https://harvard-iacs.github.io/AC215-Projects/projects/ac215-fall-2026/polyhistor/) (the page appears there once the course staff merge our submission, [pull request 38](https://github.com/Harvard-IACS/AC215-Projects/pull/38), which holds the post's text and images)
- **On Kubernetes:** the page, the agents and the API on a three-node GKE cluster built with Pulumi, on a fixed public address, **http://136.81.125.16** (it answers only while the cluster is up: we delete the cluster between uses). The guide is [deploy/k8s/README.md](deploy/k8s/README.md); the architecture is in [docs/design.md](docs/design.md#3-technical-architecture)
- **Scaling:** the API goes from one pod to three, by hand and by the autoscaler; the commands and what we measured are in [deploy/k8s/README.md](deploy/k8s/README.md#what-we-saw-on-gke), the logs in [reports/ms5/k8s/](reports/ms5/k8s/)
- **CI:** every pull request and every merge runs the lint, each service's tests with coverage, and the system tests ([.github/workflows/ci.yml](.github/workflows/ci.yml)). Every service's coverage floor is 70% or above: [the table, and what no test runs](#ci-tests-and-coverage)
- **CD:** a merge to `main` with `/deploy-app` in its message runs CI and then deploys to the cluster ([.github/workflows/deploy-app.yml](.github/workflows/deploy-app.yml); how it works, and why a merge doesn't deploy on its own: [deploy/k8s/README.md](deploy/k8s/README.md#continuous-deployment-cd)). A green run, on the merge of PR #66: [Deploy app run 49428752036](https://github.com/aidarrag/AC215_PolyHistor/actions/runs/49428752036) (CI, then a first deploy onto an empty cluster, 25 minutes); its jobs and deploy log are saved in [reports/ms5/cd/](reports/ms5/cd/)
- **Which file shows which requirement:** [reports/ms5/README.md](reports/ms5/README.md)
- **What doesn't work yet:** [Known issues and limitations](#known-issues-and-limitations)

## MS3 evidence

- **Serverless deployment:** the API on Cloud Run, reading `data-v2` from the bucket; the deploy scripts and guide in [deploy/](deploy/README.md); the service's logs, description and the live-test run in [reports/ms3/cloudrun/](reports/ms3/cloudrun/)
- **Working, tested API:** `make test-api` (unit tests on a tiny catalog, the shared packages, the embedded text search) and `make test-api-live` (health, text/image/combined search, a record and its image, a date filter, against the deployed URL: 5 passed)
- **Monitoring and logging:** every container logs one readable line per step with the data version (`LOG_FORMAT=json` for a log system); on Cloud Run those lines are structured entries in Cloud Logging, next to the service's request, latency, memory and instance metrics ([reports/ms3/cloudrun/](reports/ms3/cloudrun/))
- **The agent layer and the page:** four lens sub-agents, their tools, the curator, and the concept-graph page; screenshots in [reports/ms3/frontend/](reports/ms3/frontend/); a real-lens run against the deployed API on `data-v2` in [reports/ms3/agent/](reports/ms3/agent/); fake lenses (`AGENT_FAKE`) so the whole app runs with no key and `make test-agent` covers it
- **Data:** `data-v2` (AIC + WikiArt with generated descriptions and tags), versioned with DVC; the tagging and description work in [reports/ms3/tagging-eval/](reports/ms3/tagging-eval/summary.md) and [services/describe](services/describe/README.md)
- **MS2 evidence** stays where it was: [reports/ms2/](reports/ms2/logs/README.md) (logs, the retrieval example, screenshots) and [docs/mockup.md](docs/mockup.md)

## Team

| Area | Owner |
| --- | --- |
| Ingest, preprocess, data versioning, LLM tags, the data-v2 catalog, the concept-graph page, fake lenses, Cloud Run deployment | Alex |
| Image index (CLIP, FAISS), the visual lens | Andrew |
| Text index (chunking, embeddings, ChromaDB), the literary lens | Benedict |
| Search tools, the historical lens, Wikipedia search, generated descriptions | Kyle |
| API, the agent layer (lens loop, shared format, artist lens, curator), Docker and compose | Moksha |

## More

- [docs/architecture.md](docs/architecture.md): how the pieces connect, the formats passed between them, and how reruns skip finished work
- [docs/development.md](docs/development.md): working on one component, testing it, adding dependencies
- [docs/decisions.md](docs/decisions.md): design decisions and what's still open
