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
make run                                   # makes data/ match the versioned data (pulls from the bucket; ~2.6 GB the first time), runs every container, starts the app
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
| mcp | The agents' tools over MCP: search, exact lookups, a painting in full (record, tags, image) | [services/mcp](services/mcp/README.md) |
| agent | The lens sub-agents and the orchestrator: a brief in, a concept graph and an exhibit out | [services/agent](services/agent/README.md) |
| frontend | The web page | [services/frontend](services/frontend/README.md) |
| data-versioning | DVC: pushes and pulls versioned data to the bucket | [services/data_versioning](services/data_versioning/README.md) |
| tag | LLM tags for every painting (Claude Haiku): object type, subjects, themes, mood, period, place, context. Run by Alex only (API credits); everyone else gets the tags with the data | [services/tag](services/tag/src/main.py) |
| explore | `make eda` (a profile of the raw data) and `make viewer` (paintings with their tags, on localhost:8765) | [viewer](services/preprocess/viewer/README.md) |

Code shared between containers (data formats, file paths, logging, the search tools, the CLIP model) is in [packages/](packages/README.md). How everything connects: [docs/architecture.md](docs/architecture.md).

## The agent layer

MS2 built one search. The next step is the concept graph of [wireframe 1](docs/mockup.md): a brief explored through several lenses at once, with the reasons each painting belongs.

```
brief ─► lens sub-agents, in parallel (visual · artist · historical · literary · …)
           each: brief → its own themes → several searches per theme → judges the results, re-queries if weak
           returns: themes, candidate paintings, and an explanation for each, with the evidence behind it
      ─► orchestrator: merges the candidate pools, builds the graph (themes ↔ paintings), picks the final 10
```

- **Sub-agents** take the brief, come up with themes in their lens (e.g. "Haussmann's boulevards", "Gaslight"), and search for each theme several times. Their tools: the existing text and image search, each painting's catalog description and LLM tags (themes, subjects, context, period, place), and a web-search tool for more context on a painting (Kyle). Every sub-agent returns the same format, so the orchestrator treats them alike and new lenses can be added.
- **The orchestrator** joins their work into one graph (cross-linking paintings to other lenses' themes), then one curator call organises the exhibit into 3-5 sections (ideas that combine the lenses), picks the paintings for each with a role and a reason, and adds pairs: paintings that say something together. The page shows it by section and lets the curator swap any painting. Details: [services/agent](services/agent/README.md#the-orchestrator).
- **Built so far** (the skeleton): four lenses (visual, artist and artist relations, historical context, subjects and literary references), each a prompt file; the tools in an MCP server; the shared format in `polyhistor_schema`; a placeholder orchestrator. Try it with `make exhibit BRIEF="..."` (needs `ANTHROPIC_API_KEY`). Details: [services/agent](services/agent/README.md).

### Where your code goes

The skeleton runs end to end; each piece below is a working first draft or placeholder for its owner to replace. Owners marked TBD: claim one by putting your name here and in the file's first line.

| Piece | Owner | Where | What's there now |
| --- | --- | --- | --- |
| Visual lens | Andrew | [services/agent/src/prompts/visual.md](services/agent/src/prompts/visual.md) | A first-draft prompt |
| Artist and artist relations lens | Moksha | [services/agent/src/prompts/artist.md](services/agent/src/prompts/artist.md) | A first-draft prompt |
| Historical context lens | Kyle | [services/agent/src/prompts/historical.md](services/agent/src/prompts/historical.md) | A first-draft prompt |
| Subjects and literary references lens | Benedict | [services/agent/src/prompts/literary.md](services/agent/src/prompts/literary.md) | A first-draft prompt |
| Rules shared by every lens (evidence kinds, output) | Moksha; changes agreed with the lens owners | [services/agent/src/prompts/common.md](services/agent/src/prompts/common.md) | Done |
| Orchestrator: cross-linking, the curator (sections, picks, pairs), the fallback rule | Moksha | [orchestrator.py](services/agent/src/orchestrator.py), [curator.py](services/agent/src/curator.py), [crosslink.py](services/agent/src/crosslink.py), [selection.py](services/agent/src/selection.py) | Done (v1); evaluation next |
| Pair types of each lens | each lens owner | the "**Pair types**" paragraph at the end of the lens's prompt file | A first list by Moksha |
| Web search for the agents | Kyle | `search_wikipedia` in [services/mcp/src/server.py](services/mcp/src/server.py) | Done: Wikipedia; Anthropic's own (`AGENT_WEB_SEARCH=1`) if it falls short |
| Any other tool the agents need | whoever needs it | one `@mcp.tool` per tool in [services/mcp/src/server.py](services/mcp/src/server.py); its API endpoint in [services/api/src/main.py](services/api/src/main.py) | Search, lookups, a painting in full, similar |
| Generated descriptions for WikiArt | Kyle | [services/describe](services/describe/README.md): Gemma 4, locally, 10% of each style | Done: `desc-v1`, 10,660 paintings across 137 styles |
| `data-v2` (AIC + WikiArt) catalog and indexes | Alex (catalog), Andrew (image index), Benedict (text index) | [services/preprocess](services/preprocess/README.md), [services/index_images](services/index_images/README.md), [services/index_text](services/index_text/README.md) | Not built; the agents run on `data-v1` until then |
| Evaluating exhibits (briefs with expected paintings, an LLM judge) | TBD | a new `services/agent/eval/` | Not built |
| The shared format (Theme, PaintingLink, LensResult, …) | Moksha; change only after telling everyone | [packages/polyhistor_schema/.../models.py](packages/polyhistor_schema/src/polyhistor_schema/models.py) | Done |
| The concept-graph web page | Alex | [services/frontend](services/frontend/README.md) (calls `/agent/exhibits`) | Built: brief → exhibit grid, the graph (themes by lens, grounded/inferred edges), each lens's reasoning and evidence, replace/add/remove; saving needs accounts (MS4) |
| Fake lenses, so the app runs with no key (`AGENT_FAKE`) | Alex | [services/agent/src/fake.py](services/agent/src/fake.py), [fixtures/lenses_fake.json](services/agent/fixtures/lenses_fake.json) | Built: all lenses or a list of them |
- **Evidence:** each link between a painting and a theme records where its support comes from: the catalog text or tags (grounded), a web source, or only the image or the model's own knowledge (inferred). These become the solid and dashed lines in the wireframe.

## Data

**data-v1**, pulled from AIC on Oct 14, 2026: all 1,874 public-domain AIC paintings with an image (1,851 image files; AIC refuses 23). It is frozen: new data becomes a new version, never an overwrite. DVC stores it in `gs://polyhistor-215-project-data/dvc_store`, and git holds small `.dvc` pointer files, so a commit always identifies exactly one dataset. Every container logs the data version it used.

**WikiArt**: 103,250 paintings with metadata and images from Painter by Numbers (`data/raw/wikiart/`, 2.4 GB), the next step in coverage. Raw only for now: not yet in a catalog or the search indexes.

**LLM tags**: object type, subjects, themes, mood, period, place and context for all 1,874 AIC and 103,250 WikiArt paintings (`data/tags/`, prompt `tags-v2c`, Claude Haiku). Tags are separate files, so `data-v1` itself never changes. Prompts are versioned files in `services/tag/prompts/`, scored on a 40-painting eval set ([reports/ms3/tagging-eval/](reports/ms3/tagging-eval/summary.md)).

Both are versioned with DVC like `data-v1` and come with `make run` (or `make pull-data`).

## MS2 evidence

- **Logs:** [reports/ms2/logs/](reports/ms2/logs/README.md), with a guide to reading them: pulling the data, the pipeline on `data-v1` (with traced searches) and on sample data, the tests, and the retrieval example
- **Retrieval example:** [examples/rag_example_01.json](examples/rag_example_01.json), one complete flow from a brief to the retrieved context
- **Screenshots:** [reports/ms2/screenshots/](reports/ms2/screenshots/)
- **Mock-up:** [docs/mockup.md](docs/mockup.md), the MS1 wireframes and what the MS2 web page keeps and defers from them

## Team

| Area | Owner |
| --- | --- |
| Ingest, preprocess, data versioning, LLM tags, EDA, viewer | Alex |
| Image index (CLIP, FAISS) | Andrew |
| Text index (chunking, embeddings, ChromaDB) | Benedict |
| Search tools, retrieval example | Kyle |
| API, web page, Docker and compose | Moksha |

## More

- [docs/architecture.md](docs/architecture.md): how the pieces connect, the formats passed between them, and how reruns skip finished work
- [docs/development.md](docs/development.md): working on one component, testing it, adding dependencies
- [docs/decisions.md](docs/decisions.md): design decisions and what's still open
