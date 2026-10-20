# Shared packages

Code several containers import. Services list them as local path dependencies in `pyproject.toml`; Dockerfiles copy them in before installing.

| Package | What | Used by |
| --- | --- | --- |
| `polyhistor_schema` | `models.py` (Artwork, DocumentChunk, SearchRequest, Candidate, SearchResult), `paths.py` (every file location; the fixture/real-version guard), `logging.py` (readable log lines stamped with `DATA_VERSION`) | every Python service |
| `polyhistor_clip` | the pinned CLIP model; `embed_text`, `embed_image` | index-images, api |
| `polyhistor_search` | `search_text`, `search_images`, `search_combined` (reciprocal rank fusion), `rag_example` | api |

Tests in `polyhistor_schema/tests/` and `polyhistor_search/tests/` run in the api container: `make test-api`.
