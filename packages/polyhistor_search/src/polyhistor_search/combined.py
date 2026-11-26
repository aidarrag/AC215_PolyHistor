"""Run several searches and merge them into one ranked list. Owner: Kyle.

rrf_merge is done (standard RRF, 1 / (60 + rank), no tuning needed). search_combined works as soon as the two tools do.
"""

from polyhistor_schema import Candidate, SearchFilters
from polyhistor_schema.logging import log

from polyhistor_search.images import search_images
from polyhistor_search.text import search_text


def rrf_merge(result_lists: list[list[Candidate]], k: int = 60, top_k: int = 10) -> list[Candidate]:
    """Reciprocal rank fusion: each list adds 1 / (k + rank) to a painting's score.

    A painting found by several tools ranks higher, and its found_by lists all of them.
    """

    # keyed by artwork_id
    merged: dict[str, Candidate] = {}
    scores: dict[str, float] = {}
    for results in result_lists:
        for rank, cand in enumerate(results, start=1):
            scores[cand.artwork_id] = scores.get(cand.artwork_id, 0.0) + 1.0 / (k + rank)
            if cand.artwork_id not in merged:
                merged[cand.artwork_id] = cand.model_copy(deep=True)
            else:
                kept = merged[cand.artwork_id]
                for tool in cand.found_by:
                    if tool not in kept.found_by:
                        kept.found_by.append(tool)
                kept.matched_text = kept.matched_text or cand.matched_text
    ranked = sorted(merged.values(), key=lambda c: scores[c.artwork_id], reverse=True)
    for cand in ranked:
        cand.score = round(scores[cand.artwork_id], 6)
    return ranked[:top_k]


def search_combined(query: str, filters: SearchFilters | None = None, top_k: int = 10) -> list[Candidate]:
    pool = max(30, top_k * 3)
    images, texts = (
        search_images(text=query, filters=filters, top_k=pool),
        search_text(query, filters=filters, top_k=pool),
    )
    merged = rrf_merge([images, texts], top_k=top_k)
    image_ids, text_ids = {c.artwork_id for c in images}, {c.artwork_id for c in texts}
    log(
        "search",
        "MERGE",
        f"reciprocal rank fusion of {len(images)} image + {len(texts)} text results -> "
        f"{len(image_ids | text_ids)} paintings, {len(image_ids & text_ids)} found by both; top {len(merged)} kept",
    )
    return merged
