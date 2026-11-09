# Decisions

What we chose and why, and what's still open. Settle an open item, then update this file in the same pull request.

## Decided

| Area | Decision | Why |
| --- | --- | --- |
| Data source | All public-domain AIC paintings with an image (1,874), pulled once and frozen as `data-v1` | Public domain images and CC-BY catalog text can be stored and shown; a frozen version makes results reproducible |
| Data versioning | DVC in a container, remote `gs://polyhistor-215-project-data/dvc_store`, private bucket, access by IAM grant. Versions the raw pull, the catalog and images, and both indexes | Git tracks code and small pointer files; DVC tracks the data; no shared keys; a new machine downloads everything instead of rebuilding |
| Default setup | `make run`, which always pulls first, so `data/` matches the DVC pointers before every run (one command from a fresh clone; local edits to `data/` are undone); the 50-painting fixture is a separate version (`fixture`) for quick tests and anyone without bucket access | Everyone works on the same data; the fixture can never be mistaken for `data-v1` |
| Image model | OpenCLIP ViT-B-32, `laion2b_s34b_b79k`, weights pinned to a Hugging Face commit, baked into the image | Text and images in one vector space; pinning keeps index and queries identical |
| Image index | FAISS `IndexFlatIP` on normalized vectors (exact cosine search) | 1,850 vectors: exact search takes milliseconds, no tuning needed |
| Text model | `BAAI/bge-base-en-v1.5` (768 dimensions), pinned revision, baked into the image | Strong small retrieval model; runs on CPU |
| Chunking | One document per painting; split above 350 model tokens at sentence boundaries, one sentence of overlap, header line repeated | Most catalog entries fit whole; nothing is silently truncated |
| Vector database | ChromaDB server, one collection per data version; the saved vectors (`chunks.parquet`, `embeddings.npy`) are the versioned artifact and Chroma the serving copy | New machines restore in seconds instead of re-embedding |
| Combined search | Reciprocal rank fusion of text and image results | Merges lists whose scores aren't comparable; rewards paintings both find |
| API | FastAPI; catalog in memory; real search only (503 when an index isn't built) | Small catalog; no mock results to confuse a demo |
| Images on the page | Served by the API from the dataset | AIC's image server refuses images embedded in other sites |
| Web page | One static page behind nginx, which forwards `/api/*` to the API | No build step; works unchanged on a laptop or a VM |
| Logs | One readable line per event (time, container, data version, event, message), each search traced step by step with a request id; `LOG_FORMAT=json` for a log system | People read the MS2 logs; a log system would read JSON |
| Model weights | Baked into every image that uses them (index-text, index-images, api) at build time; containers run offline and load models at startup | Small pinned models (about 1 GB) that don't change: no download at runtime, no dependency on Hugging Face, fast first search |
| Agent layer | Lens sub-agents (visual; artist and artist relations; historical context; subjects and literary references) each turn the brief into themes, search several times per theme with the existing search tools, and return themes, candidate paintings and explanations in one shared format; an orchestrator merges them into the concept graph and picks the final 10 | Matches wireframe 1's graph of themes and paintings; each lens can be built and tested on its own; the shared format lets lenses be added without changing the orchestrator |
| Agent framework | The Anthropic Python SDK with our own small tool loop (`services/agent/src/lens.py`); the orchestrator is plain Python (`asyncio`). No agent framework and not the Claude Agent SDK | Each lens is one tool-use loop and the fan-out and merge are fixed steps; the Agent SDK brings a computer-use harness (shell, files, a process per agent) we don't need. Revisit if the orchestrator becomes dynamic (e.g. sending lenses back for more) |
| Orchestrator | Four stages. 1 Research: lenses also return up to 5 typed pairs, from a pair vocabulary each lens owner writes in its prompt. 2 Connect: merge; cross-link (Haiku, text only); criteria in code (fit, best evidence, lens agreement, image neighbours). 3 Curate: ONE strong-model call decides sections (3-5, rated core/supporting, slots by rating), the picks with roles (anchor/support/bridge) and reasons, cross-lens and cross-section pairs, a bench per section, the argument and lens weights; code checks it, one retry, then the rule. 4 Interact: on the page | An exhibit is an argument, not a ranking: sections tie the lenses into ideas a curator can defend; sections, pairs and the pick depend on each other, so one call decides them; code supplies checkable facts before and enforces the rules after. Swaps stay in the browser (Alex's page). Revisit with the evaluation: rule vs curator |
| Long runs | An exhibit runs as a background job in the agent (`POST /exhibits/jobs` → id; `GET /exhibits/jobs/{id}` → status, progress, result); the page polls every 2 s, shows each finished stage, and resumes after a reload. Jobs live in the agent's memory | A 2–3 minute request held open is fragile (timeouts, refreshes) and gives no feedback; polling is simple behind nginx. One agent container needs no more; with several, jobs move to a shared store or a task queue behind the same endpoints |
| Evidence from generated descriptions | A new evidence kind, `generated`, for quotes from model-written descriptions (WikiArt); it counts as grounded on the graph but ranks below `catalog` and `web` in the criteria | A model-written description is in our data and checkable, but it is not a curator's word; calling it `catalog` would overstate it |
| Unprefixed ids | The agents' tools refuse a bare number ("20684") with a message to use the full id | AIC and WikiArt numbers overlap: guessing `aic:` could silently return a different painting |
| Agent tools | Plain Python functions in the agent (`services/agent/src/tools.py`) that call the API over HTTP: semantic search, exact lookups by field and tag, a painting in full with its image, more-like-this, Wikipedia, and two for the orchestrator. Claude sees them through each request's `tools` list, built from each function's docstring and signature | They began in a separate MCP server (Nov 2026); it was removed: it added a container and a network hop, and nothing used what MCP adds (other MCP clients, a separately deployed tool server). The course template's MCP service is not a requirement we keep |
| Agent instructions | One prompt file per lens (`services/agent/src/prompts/<lens>.md`) after a shared `common.md`; answers validated against the shared format, invented `artwork_id`s dropped | A lens is changed or added by editing a file; the format check keeps every lens's output usable |
| Web search for the agents | Wikipedia, as one more tool (`search_wikipedia`): one MediaWiki API request returns the top 3 articles with their URL, description and opening section (about 1,000 characters), cached in memory | Free, no key, fast; articles cite as `web` evidence. Anthropic's built-in search (`AGENT_WEB_SEARCH=1`) costs per search; we switch to it if Wikipedia proves too thin |

## Open

| Owner | Item |
| --- | --- |
| Moksha | Deployment (later milestone): run on a GCP VM with a dedicated service account attached for bucket access |
| Benedict | A shared ChromaDB beyond each machine's own (e.g. one on the VM), and backups |
| Team | Serving images from cloud storage instead of the API, at deployment |
| Andrew | The `data-v2` image index: `data/indexes/data-v2/images.dvc` doesn't exist, so on data-v2 image search, `similar_paintings` and image neighbours have no index; the agents stay on data-v1 until it's pushed |
| Team | Evaluating the orchestrator: 10-15 briefs with expected paintings, Benedict's evidence checker, an LLM judge; rule vs curator |
| Lens owners | Each lens prompt (`services/agent/src/prompts/`): visual is Andrew's, artist is Moksha's, historical is Kyle's, literary is Benedict's |
| Benedict | Literary prompt, before `data-v2`: its "The collection" paragraph describes `data-v1` only (the AIC paintings) and repeats `common.md`, so shorten it to "when a reference has no painting here, say so" or cut it; consider trimming the lists of example tags and titles too, which may steer the lens toward those references. Kept for now because the current prompt is tested |
