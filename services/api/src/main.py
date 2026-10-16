"""PolyHistor API: Kyle's search tools over HTTP. Owner: Moksha.

Endpoints
  GET  /health              status, search mode, data and model versions, catalog size
  GET  /artworks/{id}       one full Artwork record
  POST /search              SearchRequest -> list[SearchResult]

MOCK_MODE
  auto  (default) use the real tools; if one isn't built yet, fall back to mock search
  true  always mock (frontend work without indexes)
  false always real (errors surface as 501)

Mock search ranks catalog records by simple word overlap, so the frontend can be built today.
Interactive docs: http://localhost:8000/docs
"""

# macOS: CLIP (torch) and FAISS each bundle an OpenMP runtime, and two in one process crash. This restarts the process
# once so they share one, so it must run first, before serving anything. Linux and Docker: returns at once.
from polyhistor_clip import use_one_openmp_on_macos

use_one_openmp_on_macos()

import json
import os
import re

import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from polyhistor_schema import Artwork, Candidate, SearchRequest, SearchResult, Versions, paths
from polyhistor_schema.logging import log, versions

app = FastAPI(title="PolyHistor API", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

MOCK_MODE = os.environ.get("MOCK_MODE", "auto").lower()


def load_catalog() -> tuple[dict[str, Artwork], str]:
    if paths.catalog_path().exists():
        df = pd.read_parquet(paths.catalog_path())
        rows, origin = df.to_dict(orient="records"), str(paths.catalog_path())
    else:
        rows = [json.loads(line) for line in paths.fixtures_path().open() if line.strip()]
        origin = str(paths.fixtures_path())
    catalog = {a.artwork_id: a for a in (Artwork.from_row(r) for r in rows)}
    return catalog, origin


CATALOG, CATALOG_ORIGIN = load_catalog()
log("api", status="catalog_loaded", artworks=len(CATALOG), origin=CATALOG_ORIGIN, mock_mode=MOCK_MODE)


def mock_search(req: SearchRequest) -> list[Candidate]:
    terms = set(re.findall(r"[a-z]+", req.query.lower()))
    scored = []
    for a in CATALOG.values():
        text = " ".join(filter(None, [a.title, a.artist, a.description, " ".join(a.subjects)])).lower()
        words = set(re.findall(r"[a-z]+", text))
        overlap = len(terms & words)
        f = req.filters
        if f.date_from and a.date_end and a.date_end < f.date_from:
            continue
        if f.date_to and a.date_start and a.date_start > f.date_to:
            continue
        scored.append(Candidate(artwork_id=a.artwork_id, score=float(overlap), found_by=["text"],
                                matched_text=f"MOCK: {overlap} matching words", source_url=a.source_url))
    scored.sort(key=lambda c: c.score, reverse=True)
    return scored[: req.top_k]


def real_search(req: SearchRequest) -> list[Candidate]:
    from polyhistor_search import search_combined, search_images, search_text

    if req.mode == "text":
        return search_text(req.query, filters=req.filters, top_k=req.top_k)
    if req.mode == "image":
        return search_images(text=req.query, filters=req.filters, top_k=req.top_k)
    return search_combined(req.query, filters=req.filters, top_k=req.top_k)


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "mock_mode": MOCK_MODE,
        "catalog_size": len(CATALOG),
        "catalog_origin": CATALOG_ORIGIN,
        "versions": Versions(**versions()).model_dump(),
    }


@app.get("/artworks/{artwork_id}", response_model=Artwork)
def get_artwork(artwork_id: str) -> Artwork:
    if artwork_id not in CATALOG:
        raise HTTPException(status_code=404, detail=f"{artwork_id} is not in the catalog")
    return CATALOG[artwork_id]


@app.post("/search", response_model=list[SearchResult])
def search(req: SearchRequest) -> list[SearchResult]:
    used = "real"
    if MOCK_MODE == "true":
        results, used = mock_search(req), "mock"
    else:
        try:
            results = real_search(req)
        except NotImplementedError as err:
            if MOCK_MODE == "false":
                raise HTTPException(status_code=501, detail=str(err))
            results, used = mock_search(req), "mock"

    # Catalog check: never return a painting that isn't in our catalog
    out = [SearchResult(**c.model_dump(), artwork=CATALOG[c.artwork_id]) for c in results if c.artwork_id in CATALOG]
    log("api", endpoint="/search", query=req.query, mode=req.mode, search=used, returned=len(out))
    return out
