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
| Agent layer | Lens sub-agents (social, political, historical, visual, …) each turn the brief into themes, search several times per theme with the existing search tools, and return themes, candidate paintings and explanations in one shared format; an orchestrator merges them into the concept graph and picks the final 10 | Matches wireframe 1's graph of themes and paintings; each lens can be built and tested on its own; the shared format lets lenses be added without changing the orchestrator |

## Open

| Owner | Item |
| --- | --- |
| Moksha | Deployment (later milestone): run on a GCP VM with a dedicated service account attached for bucket access |
| Benedict | A shared ChromaDB beyond each machine's own (e.g. one on the VM), and backups |
| Team | Serving images from cloud storage instead of the API, at deployment |
| Team | The orchestrator's workflow: how it merges the sub-agents' pools, which links between paintings and themes it adds beyond the ones the sub-agents found, and how it picks the final 10 (an LLM, a scoring rule for coverage and diversity, or both) |
| Team | The sub-agents' shared output format, and which lenses to start with |
