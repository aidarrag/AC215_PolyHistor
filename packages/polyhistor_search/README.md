# polyhistor_search

The search tools the API calls: a brief in, the best-matching paintings out. Owner: Kyle. In the agent layer, these are also the tools the lens sub-agents search with, several times per theme ([README](../../README.md#the-agent-layer)).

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
make test-api # tests/, inside the api container: no model, no ChromaDB server, no data/
```

## Tests

`make test-api` and CI run them with the API's tests, and they count toward that job's coverage (`images.py` 100%, `text.py` 98%, `combined.py` 100%). None loads a model or needs a server, so they take about two seconds:

| File | Stands in for the real parts | Checks |
| --- | --- | --- |
| `test_images.py` | a five-painting FAISS index and catalog written to a temporary folder; CLIP's text encoder replaced by one fixed vector per query | nearest first with cosine scores; "more like this" (the painting's saved vector, itself left out, `top_k` still filled); date filters, applied before the search so a filter doesn't shorten the list; paintings without a date; the refusals (both or neither argument, an id without a vector, no index, an index built with another CLIP model, files that disagree on the count) |
| `test_text.py` | the model and the collection replaced by stand-ins that record what they were asked | the query instruction in front of the query; `top_k` × 3 chunks asked for; the date filter in Chroma's syntax; one `Candidate` per painting with its best chunk; the in-memory index's filters; the loaders (no index built, the server's collection, an unknown `CHROMA_MODE`) |
| `test_text_embedded.py` | a three-chunk text index on disk, `CHROMA_MODE=embedded`, a fake encoder | the saved vectors loaded once and searched the way Chroma answers |
| `test_combined.py` | the two searches replaced by fixed rankings | `rrf_merge` (found by both ranks first, summed reciprocal ranks, inputs untouched); `search_combined` (the same query and filters to both searches, the larger pool, the merged ranking) |
| `test_neighbours.py` | a three-vector index in memory | which paintings in a set look most alike |

What they leave to the system tests (`make test-system`, [test_live.py](../../services/api/tests/test_live.py) on the fixture): the real CLIP and bge models, a real ChromaDB server, and whether the matches are any good (its search-quality tests: a query that describes a painting in other words must find it in the top 5, for text and for image search separately).
