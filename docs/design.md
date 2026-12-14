# Application design

Walkthrough of the **screenflow and wireframes**, the **solution architecture**, and the **technical architecture** . We also discuss the **data flow** of one request, as a sequence diagram, and the
**API contract**. [architecture.md](architecture.md) which has the container details and [decisions.md](decisions.md) describes the rationale behind each choice.

**Use case:** A curator types a brief ("The modern city, 1860–1930") and gets an exhibit a
curator could defend: 10 paintings from a 12,500-painting catalog, organised into a few ideas, each painting linked
to the themes it carries with evidence a visitor can check, and the tools to swap, add, keep and refine.

## 1. Screenflow and wireframes

The MS1 wireframes drew two screens: a graph of themes with the paintings connected to them, and the exhibit with
paintings swapped in and out. The built page keeps both on one screen, because the graph and the exhibit are the same
data seen two ways, and adds the brief and the progress of a run.

![Wireframe 1 (MS1): themes and the paintings connected to them](mockup/wireframe1.jpg)
![Wireframe 2 (MS1): swapping paintings in and out of the exhibit](mockup/wireframe2.jpg)

**Screenflow:**

```mermaid
flowchart LR
  A["1 · Brief<br/>type a brief, tick lenses,<br/>exhibit size, years, Trace"] -->|Generate| B["2 · Running<br/>one line per finished stage<br/>(a job, polled every 2 s)"]
  B --> C["3 · Review and refine<br/>exhibit grid · concept graph ·<br/>Lenses / Selected painting / Session tabs"]
  C -->|remove · add · swap · keep| C
  C -->|Refine: a sentence of feedback| B
  C -->|a new brief| A
  C -.->|Explore| S["search.html<br/>(the MS2 search page)"]
```

**What the screens hold, as built** (screenshots in [reports/ms3/frontend](../reports/ms3/frontend) and
[reports/ms4/cloudrun](../reports/ms4/cloudrun), the latter from the deployed URL):

| Screen | Wireframe element | Built |
| --- | --- | --- |
| Brief | the text box | `services/frontend/public/index.html`: brief, the lenses offered by `GET /agent/lenses` (a lens marked *fake* answers from a fixture), exhibit size, optional years, Trace |
| Running | — | the job's progress lines as each stage finishes (`GET /agent/exhibits/jobs/{id}`); a reload resumes the same job |
| Review: the graph | wireframe 1 | the concept graph (`js/map.js`): a ring of themes grouped by lens, the exhibit's paintings inside; with the curator, the ring is cut into its ideas (sections); hover a theme to see its paintings, click to lock |
| Review: the exhibit | wireframe 2 | the exhibit grid in the curator's order (anchor first per section), each painting with the lenses that found it; the **Lenses** tab (summary, reasoning, themes with rationale, the turn-by-turn trace); the **Selected painting** tab (catalog record, its themes, every lens's explanation and the kind of evidence) |
| Refine | wireframe 2 | remove, add from the pool, swap with the section's bench, keep; **Refine** sends a sentence and re-runs only the curator; the **Session** tab holds the edits and *Export JSON* |

Two things from the wireframes are not built and are scoped out of MS4: saved exhibits and user accounts (the
preference pairs of wireframe 2 need somewhere to live), and a public gallery of exhibits. Both are future work
and need a database the app does not have yet.

![The deployed page after a run](../reports/ms4/cloudrun/01-deployed-page.jpg)

## 2. Solution architecture

The lecture's three layers: **Process** (what people do), **Execution** (the code that fulfils it) and **State**
(what is kept between runs). Each arrow is labelled with the interaction.

```mermaid
flowchart TB
  subgraph P["Process · people"]
    U["Curator (the user)<br/>writes a brief · reviews the graph ·<br/>swaps, keeps, refines · exports"]
    D["Developer<br/>builds a data version · deploys ·<br/>edits a lens prompt"]
    O["Lens owner<br/>writes one lens's instructions<br/>and its pair vocabulary"]
  end
  subgraph E["Execution · code"]
    FE["Frontend<br/>the concept-graph page"]
    AG["Agents<br/>4 lens sub-agents · orchestrator · curator"]
    API["Backend API<br/>search · records · images"]
    PL["Data pipeline<br/>ingest · preprocess · index"]
    TG["Enrichment<br/>LLM tags · generated descriptions"]
    LLM["LLM APIs<br/>Claude Haiku (lenses) · Claude Opus (curator)<br/>Gemma, local (descriptions)"]
    WEB["Wikipedia<br/>background facts"]
  end
  subgraph S["State · source, data, models"]
    SRC["Source control<br/>GitHub: code, prompts, .dvc pointers"]
    REG["Artifact Registry<br/>container images"]
    DS["Data store<br/>GCS bucket: raw pulls, catalog,<br/>images, tags, descriptions, indexes"]
    KB["Knowledge base<br/>catalog + tags (JSON) ·<br/>CLIP image index · bge text index"]
    MD["Models<br/>CLIP ViT-B-32 · bge-base ·<br/>pinned, baked into images"]
  end
  U -->|brief, edits| FE
  FE -->|POST /exhibits/jobs · polls| AG
  FE -->|records, thumbnails| API
  AG -->|tool calls: search, lookup,<br/>read a painting, neighbours| API
  AG -->|messages.create · tool use| LLM
  AG -->|search_wikipedia| WEB
  API -->|loads at start| KB
  API -->|embeds queries| MD
  PL -->|builds| KB
  PL -->|reads sources from| DS
  TG -->|writes tags, descriptions| DS
  TG -->|prompts| LLM
  D -->|make pipeline · make push-data| PL
  D -->|make deploy-app| REG
  O -->|prompts/&lt;lens&gt;.md| SRC
  SRC -->|CI builds| REG
  DS -->|make pull-data · the mount| KB
```

Reading it against the problem: the curator's process is *brief → review → refine*; the Execution blocks that fulfil
it are the page (brief and review), the agents (the exhibit), the API (every fact about a painting) and, offline, the
pipeline and enrichment that make the knowledge base; the State is the versioned data in the bucket, the code and
prompts in git, the images in the registry, and two small pinned models. The LLMs are an external Execution block
with no state of ours: every call sends everything it needs.

**Agent building blocks** (the lecture's agent slide): the *tools* are plain Python functions over the API
(`services/agent/src/tools.py`); the *harness* is one tool-use loop per lens (`lens.py`); the *orchestrator* is
plain code (`orchestrator.py`: fan out, merge, one curator call, assemble); the *instructions* are prompt files; the
*memory* is the conversation of one run (nothing persists between briefs, by design: an exhibit is reproducible from
its brief and the data version).

## 3. Technical architecture

From development to deployment. The same three images (frontend, agent, api) run on a laptop under docker compose
and on a Kubernetes cluster on Google Cloud (Milestone 5). What changes is where the data comes from, how the pieces
find each other, and which model the agents call. Milestone 4's Cloud Run deployment is kept as a second path
([deploy/README.md](../deploy/README.md)); the cluster is the one we demo.

```mermaid
flowchart LR
  subgraph DEV["Developer laptop · docker compose (make run)"]
    direction TB
    BR["browser<br/>localhost:3000"]
    NG["frontend<br/>nginx :80 → :3000<br/>/api/* → api · /agent/* → agent"]
    AGC["agent<br/>uvicorn :8000 → :8002"]
    APC["api<br/>uvicorn :8000 → :8000"]
    CH["chromadb<br/>:8000 → :8001"]
    DATA["./data (DVC working copy)<br/>processed/ indexes/ tags/ descriptions/"]
    PIPE["pipeline containers<br/>ingest → preprocess → index-images → index-text<br/>tag · describe (tools profile)"]
    BR --> NG --> AGC
    NG --> APC
    AGC -->|API_URL| APC
    APC --> CH
    APC -->|/data| DATA
    PIPE -->|writes| DATA
  end
  subgraph GH["GitHub"]
    REPO["repo: code, prompts, .dvc pointers<br/>branch protection: CI summary"]
    CI["ci.yml: lint · tests with coverage (floor 70) ·<br/>image builds · system tests on the fixture"]
    CD["deploy-app.yml: /deploy-app on main →<br/>CI, then make gke-deploy as github-deployer"]
    REPO --> CI --> CD
  end
  subgraph GCP["Google Cloud · project ac-215-project-511620 · us-central1"]
    direction TB
    AR["Artifact Registry<br/>polyhistor/api, agent, frontend<br/>tagged by commit, pinned by digest"]
    BK["GCS bucket<br/>dvc_store/ (DVC) · releases/&lt;version&gt;/ (plain)"]
    VX["Vertex AI<br/>Gemini (testing)"]
    subgraph GKE["GKE cluster polyhistor-cluster (Pulumi: VPC, subnet, Cloud NAT; 3 × e2-standard-2)"]
      direction TB
      GW["Gateway · global external load balancer<br/>fixed address polyhistor-gateway-ip"]
      FE["frontend Deployment<br/>2 pods · nginx :80"]
      AG["agent Deployment<br/>1 pod (jobs in memory) · :8000"]
      AP["api Deployment<br/>1–3 pods (HPA, CPU 70%) · :8000"]
      GW --> FE
      FE -->|/agent/*| AG
      FE -->|/api/*| AP
      AG -->|API_URL=http://api:8000| AP
    end
    LOG["Cloud Logging + Monitoring<br/>LOG_FORMAT=json · load balancer metrics"]
    BK -->|"releases/data-v2 at /data<br/>GCS FUSE, read-only, Workload Identity"| AP
    AG -->|LLM_PROVIDER=openai, Workload Identity| VX
    AR --> GKE
    GKE --> LOG
  end
  EXT["Anthropic API (production) · Wikipedia · AIC API · WikiArt"]
  DATA <-->|make push-data / pull-data| BK
  DEV -->|git push / PR| REPO
  DEV -->|make gke-up · gke-deploy| GKE
  CD -->|push images · kubectl apply| AR
  AGC --> EXT
  AG --> EXT
  PIPE -->|ingest| EXT
  PUB["anyone<br/>http://136.81.125.16"] --> GW
```

**Containers and where they run.** Every service listens on its own port inside the container; compose publishes it
on the laptop, and on the cluster a Kubernetes Service gives it a name the others call (`http://api:8000`).

| Service | Image (`services/<name>/Dockerfile`) | In the container | Compose | GKE (`deploy/k8s/base`, `deploy/k8s/gke`) |
| --- | --- | --- | --- | --- |
| frontend | nginx 1.27 + `public/` + `nginx.conf.template` | :80 | :3000 | Deployment, 2 pods, behind the Gateway; nginx resolves `api` and `agent` through the cluster's DNS |
| agent | python 3.11, FastAPI, the Anthropic SDK; no models | :8000 | :8002 | Deployment, 1 pod, `Recreate` (an exhibit job lives in the process); the Anthropic key from a Secret when deployed with `REAL=1`; Gemini on Vertex AI with `make agent-gemini` |
| api | python 3.11, FastAPI, CLIP + bge + FAISS baked in | :8000 | :8000 | Deployment, 1 to 3 pods (`hpa.yaml`, CPU 70%), 1 CPU / 2 GiB requested; the data release mounted read-only from the bucket (GCS FUSE CSI); its own ServiceAccount, trusted by the bucket |
| chromadb | `chromadb/chroma:0.5.23` | :8000 | :8001 | not deployed: the API searches the saved vectors in memory (`CHROMA_MODE=embedded`) |
| ingest, preprocess, index-images, index-text, tag, describe, data-versioning | python 3.11 each; `describe` runs Gemma locally | — | run to completion | not deployed: batch jobs on a laptop, released to the bucket with `make release-data` |

**Cloud building blocks** (the lecture's table): container registry = Artifact Registry; object storage = the GCS
bucket; orchestration = GKE, created and deleted with Pulumi (`make gke-up`, `make gke-down`; the state lives in
`gs://ac-215-project-511620-pulumi-state`); load balancing = the Gateway API on a reserved address, so the URL survives
a rebuilt cluster; scaling = a HorizontalPodAutoscaler on the API (`deploy/k8s/hpa.yaml`, measured in
`reports/ms5/k8s/gke-scaling.log`); CI/CD = GitHub Actions; logs and metrics = Cloud Logging and Monitoring; the LLM
platform is Anthropic's API in production, with Gemini on Vertex AI as the cheap testing path (lenses on Gemini 3.5
Flash-Lite, the curator on Gemini 3.8 Flash; `services/agent/src/openai_compat.py`).

**Identity and secrets.** No key is in git or in an image. Locally, `.env` holds `ANTHROPIC_API_KEY` and the DVC key
sits outside the repo (`../secrets/`). On the cluster nothing needs a key file: the API's pods read the bucket and
the agent's pod calls Vertex AI as themselves (Workload Identity); the nodes' account (`gke-nodes`) may only pull
images and write logs; the Anthropic key becomes a Kubernetes Secret only when a deploy asks for real lenses
(`REAL=1`). CD signs in as `github-deployer`, whose key is a repository secret and whose roles are limited to pushing
images, applying the workloads, reading the address and reading the data release: it cannot create or delete the
cluster or change anyone's access. Details: [deploy/k8s/README.md](../deploy/k8s/README.md).

## 4. Data flow: one request, end to end

Two flows matter: building a data version (offline, once per version) and answering a brief (online, every time).

**Building a version.** `make pipeline` runs the containers in order; each reads and writes `data/` and skips itself
when its output for `DATA_VERSION` exists.

```mermaid
flowchart LR
  AIC["AIC search API"] --> IN["ingest<br/>raw/aic/&lt;date&gt;/records.jsonl"]
  WA["WikiArt CSV + images"] --> PP
  IN --> PP["preprocess<br/>processed/&lt;v&gt;/artworks.parquet + images/"]
  DESC["describe (Gemma)<br/>descriptions/desc-v1"] --> PP
  PP --> II["index-images (CLIP)<br/>indexes/&lt;v&gt;/images: faiss.index, id_map"]
  PP --> IT["index-text (bge)<br/>indexes/&lt;v&gt;/text: chunks, embeddings → ChromaDB"]
  PP --> TAG["tag (Claude Haiku)<br/>tags/tags-v2c"]
  II & IT & TAG --> DVC["make push-data<br/>.dvc pointers in git, blobs in the bucket"]
  DVC --> REL["make release-data<br/>releases/&lt;v&gt;/ for the deployed API"]
```

**Answering a brief.** The sequence below is one `Generate` with real lenses; with `AGENT_FAKE` the lens loop is
replaced by a fixture read and the curator is skipped (the rule picks).

```mermaid
sequenceDiagram
  autonumber
  participant B as Browser (app.js)
  participant N as nginx
  participant A as agent (main.py / jobs.py)
  participant O as orchestrator.py
  participant L as lens.py ×4
  participant C as Claude Haiku
  participant T as tools.py
  participant P as api (main.py)
  participant K as curator.py
  participant Q as Claude Opus

  B->>N: POST /agent/exhibits/jobs {brief, lenses, exhibit_size, filters}
  N->>A: POST /exhibits/jobs
  A->>A: check_request (422 unknown lens, 503 no key)
  A->>O: jobs.start(build_exhibit) as an asyncio task
  A-->>B: {id}
  loop every 2 s until done
    B->>N: GET /agent/exhibits/jobs/{id}
    N->>A: GET /exhibits/jobs/{id}
    A-->>B: {status, progress[], result}
  end
  par one loop per lens, in parallel
    O->>L: run_lens(lens, req, tools)
    loop ≤ 12 turns
      L->>C: messages.create(system = common.md + lens.md, tools, messages)
      C-->>L: text + tool_use blocks
      L->>T: tools.call(name, args) for each tool_use
      T->>P: POST /search · GET /artworks… · GET /images/…
      P-->>T: hits, records, JPEG
      T-->>L: tool_result blocks (text, image)
    end
    C-->>L: submit_result {reasoning, summary, themes, links, pairs}
    L-->>O: LensRun (LensResult, trace, paintings)
  end
  O->>O: merge() → ConceptGraph, failed lenses recorded
  O->>T: get_cards, image_neighbours (prepare)
  T->>P: GET /artworks/{id} + images · POST /artworks/neighbours
  O->>K: curate(brief, size, lenses, graph, paintings, neighbours, cards)
  K->>Q: messages.create(system = curator.md, tools = [submit_exhibit], the dossier)
  Q-->>K: submit_exhibit {argument, sections, picks, bench, pairs}
  K->>K: check(), one retry with the errors, else the rule (selection.py)
  K-->>O: Curation
  O-->>A: ExhibitResponse (job.result, status done)
  A-->>B: result on the next poll
  B->>B: model.js buildModel → map.js draws the graph
  B->>N: GET /api/artworks/{id} · GET /api/images/… (the selected painting, thumbnails)
  N->>P: the same, with the /api prefix removed
```

Refine is steps 19–27 only: `POST /exhibits/refine/jobs {exhibit, feedback, keep}` re-runs the curator on the
previous response's research and the page polls the same way.

**Where the ranking lives.** Similarity ranking (bge text vectors, CLIP image vectors, reciprocal rank fusion when
combined) is the API's job, inside steps 13–14; the agents never see a score they must rank by. The lenses choose by
reading the hits and the paintings; the curator chooses by the lenses' evidence and the images; the fallback rule
ranks by link strength × evidence weight. Retrieval is similarity; the exhibit is argument.

## 5. API contract

Every shape is a Pydantic model in [`packages/polyhistor_schema/src/polyhistor_schema/models.py`](../packages/polyhistor_schema/src/polyhistor_schema/models.py),
shared by the agents, the API and (as JSON) the page. The page reaches both services through nginx with the `/api`
and `/agent` prefixes; the agents reach the API directly at `API_URL`.

### The agent service (`services/agent`, `/agent/*` from the page)

| Route | Body → response | Notes |
| --- | --- | --- |
| `POST /exhibits/jobs` | `ExhibitRequest` → `{id}` | starts a run in the background; 422 unknown lens, 503 a real lens without a key |
| `GET /exhibits/jobs/{id}` | → `{id, brief, status: running·done·failed, progress: [{seconds, message}], seconds, error, result: ExhibitResponse}` | the page polls this; 404 after a restart ("generate again") |
| `POST /exhibits/refine/jobs` | `RefineRequest` → `{id}` | only the curator again, ~40 s; 503 without a key |
| `POST /exhibits` | `ExhibitRequest` → `ExhibitResponse` | one request, for scripts and tests; 502 if every lens failed |
| `GET /lenses` | → `["artist", "historical", "literary", "visual"]` | one per prompt file |
| `GET /health` | → `{status, model, lenses, fake_lenses, api_url, web_search}` | |

```text
ExhibitRequest   brief: str · lenses: list[str] | None (all) · exhibit_size: int = 10 (1–15) ·
                 filters: {date_from, date_to} · debug: bool (include each lens's trace)
RefineRequest    exhibit: ExhibitResponse (as the page has it) · feedback: str · keep: list[str] · exhibit_size?
ExhibitResponse  brief · exhibit: [artwork_id] in order · graph: ConceptGraph · lenses: {lens: LensResult} ·
                 paintings: {id: PaintingSummary} · failed_lenses: {lens: reason} ·
                 curated_by: "curator" | "rule" · argument · sections: [Section] · picks: [Pick] ·
                 bench: {section_id: [artwork_id]} · pairs: [Pair] · traces?: {lens: [TraceTurn]}
ConceptGraph     themes: [Theme{theme_id "<lens>:<slug>", lens, name, description, rationale}] ·
                 artwork_ids: the pool · links: [PaintingLink{artwork_id, theme_id, strength 0–1,
                 explanation, evidence: [{kind: catalog|generated|tags|web|image|knowledge, detail, source_url?}]}]
LensResult       lens · summary · reasoning · themes · links · pairs (≤5) · tool_calls
Section / Pick   {section_id, title, idea, rating: core|supporting, theme_ids} ·
                 {artwork_id, section_id, role: anchor|support|bridge, reason}
Pair             {a, b, type "<lens>:<relation>", explanation, evidence, proposed_by}
```

A link's **support** is derived, not sent: *grounded* when any evidence is catalog, generated or tags; *web* when a
web source; *inferred* otherwise (`PaintingLink.support` in Python, `support()` in `js/model.js`: the same rule,
and the solid/dashed edges on the graph).

### The catalog API (`services/api`, `/api/*` from the page, `API_URL` for the tools)

| Route | Body / params → response | Used by |
| --- | --- | --- |
| `POST /search` | `{query, mode: text·image·combined, top_k, filters{date_from, date_to}}` → `[SearchResult{artwork, score, found_by, matched_text}]` | `search_paintings`, the MS2 page |
| `GET /artworks` | `?artist&title&style&tag&date_from&date_to&limit` → `[ArtworkWithTags]` | `find_paintings` |
| `GET /artworks/{id}` | → `Artwork` | `get_painting`, `get_cards`, the Selected painting tab |
| `GET /artworks/{id}/tags` | → `PaintingTags` (404 when none) | `get_painting`, the page |
| `GET /artworks/{id}/similar` | `?top_k` → `[SearchResult]` (CLIP) | `similar_paintings` |
| `POST /artworks/neighbours` | `{artwork_ids, k}` → `{id: [[other_id, cosine], …]}` | `image_neighbours` (the curator's look-alikes) |
| `GET /images/<n>.jpg`, `/images/wikiart-<n>.jpg` | → JPEG | thumbnails, the tools' image blocks |
| `GET /health` | → `{status, catalog_size, catalog, versions{dataset_version, clip_model, text_embedding_model, git_commit}}` | the page's sidebar, the smoke tests |

```text
Artwork          artwork_id "aic:<n>" | "wikiart:<n>" · source · title · artist · date_display · date_start ·
                 date_end · medium · place_of_origin · style · subjects · description · description_source:
                 catalog | generated | None · image_local_path · rights_status · source_url · dataset_version
PaintingTags     object_type · subjects · themes · mood · period · place · context · basis · model · prompt_version
```

Ids carry their collection because AIC and WikiArt numbers overlap; the tools refuse a bare number.

### Contracts between pipeline steps

Unchanged from [architecture.md](architecture.md#formats-passed-between-components): `artworks.parquet` (one row per
`Artwork`), `faiss.index` + `id_map.json` + `embeddings.npy`, the Chroma collection `artworks-<v>` (also saved as
`chunks.parquet` + `embeddings.npy`), `tags/<version>/<source>-<v>.jsonl`, `descriptions/<version>/wikiart.jsonl`.

## 6. Checks against the scope

The lecture's test: every feature has a screen, every screen's actions have an Execution block, every block has a
container, every container has a folder.

| Feature (MS1 proposal) | Screen | Execution | Container | Folder |
| --- | --- | --- | --- | --- |
| A brief becomes an exhibit | Brief → Running → Review | agents (lenses, orchestrator, curator), API | agent, api | `services/agent`, `services/api` |
| Themes with evidence, on a graph | Review: graph, Lenses tab | `model.js`, `map.js`; `PaintingLink.evidence` | frontend | `services/frontend` |
| Swap, add, keep | Review: exhibit grid, bench | `app.js` (in the browser) | frontend | `services/frontend` |
| Refine an exhibit | Refine → Running | `orchestrator.refine`, curator | agent | `services/agent` |
| Text and image search | search.html; the tools | `polyhistor_search`, the indexes | api, index-* | `packages/polyhistor_search`, `services/index_*` |
| A growing, versioned catalog | — (offline) | ingest, preprocess, tag, describe, DVC | pipeline, data-versioning | `services/*`, `data/` |
| Saved exhibits, accounts, a public gallery | not built | — | — | future work (needs a database) |
