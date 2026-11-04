# polyhistor_search

The search tools the API calls: a brief in, the best-matching paintings out. Owner: Kyle. In the agent layer, these are also the tools the lens sub-agents search with, several times per theme ([README](../../README.md#next-the-agent-layer)).

Text and image search work very similarly:

1. **Read the index's `index_meta.json`** to get the exact embedding model the index was built with, so the query lands in the same vector space as the paintings.
2. **Embed the query** with that model.
3. **Return the `top_k` nearest paintings**, best first, as `Candidate`s.

| Function | Model (from `index_meta.json`) | Searches | Score |
| --- | --- | --- | --- |
| `search_text` | bge, at its pinned revision; the query gets bge's instruction in front | ChromaDB chunks. Asks for `top_k` × 3 chunks, since one painting can have several, then keeps each painting's best chunk | 1 − cosine distance |
| `search_images` | CLIP via `polyhistor_clip` (note: refuses an index built with another model). `artwork_id=` instead of text gives "more like this" | FAISS image vectors (one per painting, so no overfetch) | cosine similarity |
| `search_combined` | both of the above | Runs both (each asked for `max(30, top_k × 3)`), then merges them: a painting found by both appears once, ranks higher, and lists both tools in `found_by` | reciprocal rank fusion |

- Date filters (`date_from`, `date_to`) apply to each painting's start year; paintings with no known date are left out when a filter is set.
- Models and indexes load once per process (`text.warm_up()`, `images.warm_up()`; the API calls both at startup).

| | |
| --- | --- |
| Reads | `data/indexes/<v>/text/index_meta.json` + the ChromaDB collection; `data/indexes/<v>/images/` (FAISS index, id map, vectors) + the catalog for dates |
| Returns | `list[Candidate]`: `artwork_id`, `score`, `found_by`, `matched_text` (text search only), `source_url` |
| Settings | `DATA_VERSION`, `CHROMA_HOST`, `CHROMA_PORT` |

```bash
make api      # the API on :8000 calls these tools
make test-api # tests/ (rrf_merge), inside the api container
```
