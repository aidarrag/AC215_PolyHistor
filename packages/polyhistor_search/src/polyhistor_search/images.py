"""Visual search over Andrew's FAISS index. Owner: Kyle.

To implement:
  1. Load faiss.index + id_map.json from paths.index_dir("images") once (cache it).
  2. Text query: embed with the SAME CLIP model Andrew used (CLIP_MODEL), normalize to length 1.
     "More like this": look up that painting's own vector instead.
  3. Search FAISS (inner product = cosine on normalized vectors), map rows to artwork_ids,
     apply filters, return top_k Candidates with found_by=["image"].
"""

from polyhistor_schema import Candidate, SearchFilters


def search_images(
    text: str | None = None,
    artwork_id: str | None = None,
    filters: SearchFilters | None = None,
    top_k: int = 10,
) -> list[Candidate]:
    raise NotImplementedError("search_images is not built yet (Kyle)")
