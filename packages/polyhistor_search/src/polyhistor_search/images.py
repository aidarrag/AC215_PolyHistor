"""Visual search over Andrew's FAISS index. Owner: Kyle.

Two ways in:
  text        "rainy Paris street" -> embedded with polyhistor_clip.embed_text (Andrew's pinned CLIP model, exactly
              as the images were embedded) -> nearest painting images
  artwork_id  "more like this": that painting's own image vector (its row in embeddings.npy) -> nearest other paintings

The index, its id map, the vectors and each painting's date load once, on the first search (or call warm_up() at API
startup). index_meta.json must name the same CLIP model and weights as polyhistor_clip, or the vectors wouldn't compare.

Scores: vectors are normalized and the index is IndexFlatIP, so score = inner product = cosine similarity (higher is
better). Text-to-image scores run much lower than text-to-text ones (about 0.2 to 0.4 for a good match), and
image-to-image scores higher (about 0.7 to 0.9), so compare scores only within one result list.

Filters: date_from / date_to apply to the painting's date_start from the catalog, like search_text. Paintings with no
known date_start are left out whenever a date filter is set. FAISS searches only the allowed rows (an IDSelector), so a
filter never shortens the result list below top_k when enough paintings match.

macOS: a process that uses CLIP (torch) and FAISS together must call polyhistor_clip.use_one_openmp_on_macos() first
thing, before serving anything (the API does it at the top of services/api/src/main.py).
"""

import json
import time
from functools import lru_cache

import faiss
import numpy as np
import pyarrow.parquet as pq
from polyhistor_clip import embed_text, load_model, model_info
from polyhistor_schema import Candidate, SearchFilters, paths
from polyhistor_schema.logging import duration, log


@lru_cache(maxsize=1)
def _index_meta() -> dict:
    """Load index metadata from index_meta.json and check it was built with polyhistor_clip's model."""
    path = paths.index_dir("images") / "index_meta.json"
    meta = json.loads(path.read_text()) if path.exists() else {}
    if meta.get("status") != "built":
        raise RuntimeError(
            f"No image index built for {paths.data_version()} ({path}). "
            "Build it with `docker compose up --no-deps index-images`"
        )
    ours = model_info()
    differs = [k for k in ("clip_model", "pretrained", "weights_revision") if meta.get(k) != ours[k]]
    if differs:
        raise RuntimeError(
            f"The image index was built with another CLIP model than polyhistor_clip's ({differs}); "
            "rebuild it with FORCE_REBUILD=1"
        )
    return meta


@lru_cache(maxsize=1)
def _index() -> dict:
    """The FAISS index, row -> artwork_id, artwork_id -> row, the vectors, and each row's date_start and source_url."""
    meta = _index_meta()
    folder = paths.index_dir("images")
    index = faiss.read_index(str(folder / meta["files"]["index"]))
    id_map = json.loads((folder / meta["files"]["id_map"]).read_text())
    ids = [id_map[str(row)] for row in range(len(id_map))]
    vectors = np.load(folder / meta["files"]["embeddings"])
    if not index.ntotal == len(ids) == len(vectors) == meta["count"]:
        raise RuntimeError(
            f"Image index files disagree: faiss {index.ntotal}, id_map {len(ids)}, "
            f"embeddings {len(vectors)}, index_meta.json {meta['count']} rows"
        )

    # FAISS holds no metadata: dates (for filters) and links come from the catalog, aligned with the FAISS rows
    catalog = pq.read_table(
        paths.catalog_path(), columns=["artwork_id", "date_start", "source_url", "title"]
    ).to_pydict()
    titles = dict(zip(catalog["artwork_id"], catalog["title"], strict=False))  # for logs only
    by_id = dict(
        zip(catalog["artwork_id"], zip(catalog["date_start"], catalog["source_url"], strict=False), strict=False)
    )
    dates = np.array([by_id.get(a, (None, None))[0] for a in ids], dtype=float)  # None -> NaN: no known date
    urls = [by_id.get(a, (None, None))[1] for a in ids]

    log(
        "search_images",
        "LOADED",
        f"image index: {index.ntotal:,} vectors in {paths.show(folder / meta['files']['index'])}, "
        f"CLIP {meta['clip_model']} ({meta['pretrained']})",
    )
    return {
        "index": index,
        "ids": ids,
        "row_of": {a: i for i, a in enumerate(ids)},
        "vectors": vectors,
        "titles": titles,
        "dates": dates,
        "urls": urls,
    }


def warm_up() -> None:
    """Load the CLIP model and the index now instead of on the first search - reduces first-request latency."""
    load_model()
    _index()


def _allowed_rows(dates: np.ndarray, filters: SearchFilters | None) -> np.ndarray | None:
    """FAISS rows whose date_start passes the filters (None means no filter). Unknown dates (NaN) never pass."""
    if filters is None or (filters.date_from is None and filters.date_to is None):
        return None
    keep = ~np.isnan(dates)
    if filters.date_from is not None:
        keep &= dates >= filters.date_from
    if filters.date_to is not None:
        keep &= dates <= filters.date_to
    return np.flatnonzero(keep).astype("int64")


def search_images(
    text: str | None = None,
    artwork_id: str | None = None,
    filters: SearchFilters | None = None,
    top_k: int = 10,
) -> list[Candidate]:
    if (text is None) == (artwork_id is None):
        raise ValueError("search_images takes either text or artwork_id, not both or neither")
    idx = _index()

    started = time.time()
    if text is not None:
        query, skip = embed_text(text), None
        log(
            "search_images",
            "EMBED",
            f"brief -> CLIP text encoder -> {len(query)} numbers ({duration(time.time() - started)})",
        )
    else:
        if artwork_id not in idx["row_of"]:
            raise ValueError(
                f"{artwork_id} has no image vector (not in the catalog, or its image was skipped: "
                "see skipped_ids in index_meta.json)"
            )
        query, skip = idx["vectors"][idx["row_of"][artwork_id]], artwork_id
        log("search_images", "EMBED", f"more like this: {artwork_id}'s own image vector")
    k = top_k + (skip is not None)  # more like this: one extra, since the painting finds itself first

    rows = _allowed_rows(idx["dates"], filters)
    params = None if rows is None else faiss.SearchParameters(sel=faiss.IDSelectorBatch(rows))
    started = time.time()
    scores, found = idx["index"].search(query.reshape(1, -1).astype("float32"), k, params=params)

    results = []
    for score, row in zip(scores[0], found[0], strict=False):
        if row < 0:  # FAISS pads with -1 when fewer than k rows are allowed
            break
        if idx["ids"][row] == skip:
            continue
        results.append(
            Candidate(
                artwork_id=idx["ids"][row],
                score=round(float(score), 4),
                found_by=["image"],
                source_url=idx["urls"][row],
            )
        )
    results = results[:top_k]
    searched = (
        f"{len(rows):,} paintings with a known start year in range"
        if rows is not None
        else f"all {idx['index'].ntotal:,} images"
    )
    log(
        "search_images",
        "FAISS",
        f"{len(results)} nearest images among {searched} ({duration(time.time() - started)})\n"
        "best: " + " · ".join(f"{idx['titles'].get(c.artwork_id, c.artwork_id)} {c.score:.2f}" for c in results[:3]),
    )
    return results


def neighbours(artwork_ids: list[str], k: int = 3) -> dict[str, list[tuple[str, float]]]:
    """For each painting, the k others among `artwork_ids` whose images are most alike (cosine of the CLIP image
    vectors), best first. Paintings without an image vector are left out. Used by the agents' orchestrator to check
    "these two look alike" claims (visual echoes) against the images."""
    idx = _index()
    ids = [a for a in dict.fromkeys(artwork_ids) if a in idx["row_of"]]
    if len(ids) < 2:
        return {}
    vectors = idx["vectors"][[idx["row_of"][a] for a in ids]].astype("float32")
    sims = vectors @ vectors.T  # normalized vectors: dot product = cosine
    np.fill_diagonal(sims, -np.inf)
    out = {}
    for i, a in enumerate(ids):
        best = np.argsort(-sims[i])[:k]
        out[a] = [(ids[j], round(float(sims[i, j]), 4)) for j in best]
    return out
