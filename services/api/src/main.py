"""PolyHistor API: Kyle's search tools over HTTP. Owner: Moksha.

Endpoints
  GET  /health              status, data and model versions, catalog size
  GET  /artworks/{id}       one full Artwork record
  POST /search              SearchRequest -> list[SearchResult]
  GET  /images/<id>.jpg     the painting images from the dataset (an Artwork's image_local_path, under /)

Reads DATA_VERSION's catalog at startup and searches its two indexes, so both must be built (make run) or pulled
(make pull-data) first. Interactive docs: http://localhost:8000/docs
"""

# macOS: CLIP (torch) and FAISS each bundle an OpenMP runtime, and two in one process crash. This restarts the process
# once so they share one, so it must run first, before serving anything. Linux and Docker: returns at once.
from polyhistor_clip import use_one_openmp_on_macos

use_one_openmp_on_macos()

import time
import uuid

import pandas as pd
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles

from polyhistor_schema import Artwork, Candidate, SearchRequest, SearchResult, Versions, paths
from polyhistor_schema.logging import duration, log, versions
from polyhistor_search import search_combined, search_images, search_text
from polyhistor_search.images import warm_up as warm_up_images
from polyhistor_search.text import warm_up as warm_up_text

app = FastAPI(title="PolyHistor API", version="0.1.0")


def load_catalog() -> dict[str, Artwork]:
    if not paths.catalog_path().exists():
        raise SystemExit(f"No catalog at {paths.catalog_path()}: get {paths.data_version()} with `make pull-data` "
                         "(or run the fixture with `make fixture`)")
    df = pd.read_parquet(paths.catalog_path())
    return {a.artwork_id: a for a in (Artwork.from_row(r) for r in df.to_dict(orient="records"))}


_started = time.time()
CATALOG = load_catalog()
log("api", "START", f"catalog: {len(CATALOG):,} paintings from {paths.show(paths.catalog_path())}")

# Load both models and indexes now (weights are baked into the image), so the first search doesn't wait. If an index
# isn't built or ChromaDB isn't answering yet, log it and carry on: the first search retries, and answers 503 if the
# index really is missing.
for name, warm_up in (("images", warm_up_images), ("text", warm_up_text)):
    try:
        warm_up()
    except Exception as err:
        log("api", "WARNING", f"{name} index not loaded yet ({str(err)[:200]}); the first search retries", level="warning")
log("api", "READY", f"started in {duration(time.time() - _started)}; serving on port 8000 "
    f"(git {versions()['git_commit']})")

# Serve the dataset's own images (pulled with DVC) rather than linking to artic.edu: AIC's image server refuses
# requests that carry another site's Referer (403), which is every <img> on our page. Paths match image_local_path.
app.mount("/images", StaticFiles(directory=paths.images_dir(), check_dir=False), name="images")


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "catalog_size": len(CATALOG),
        "catalog": str(paths.catalog_path()),
        "versions": Versions(**versions()).model_dump(),
    }


@app.get("/artworks/{artwork_id}", response_model=Artwork)
def get_artwork(artwork_id: str) -> Artwork:
    if artwork_id not in CATALOG:
        raise HTTPException(status_code=404, detail=f"{artwork_id} is not in the catalog")
    return CATALOG[artwork_id]


# What /docs pre-fills under "Try it out". Without these, Swagger invents "date_from": 0, "date_to": 0 (only paintings
# dated year 0 or earlier), so the example request returns nothing.
SEARCH_EXAMPLES = {
    "brief": {"summary": "A brief", "value": {"query": "rainy Paris street", "mode": "combined", "top_k": 10}},
    "dated": {"summary": "A brief with a date range",
              "value": {"query": "people at leisure by the water", "top_k": 10,
                        "filters": {"date_from": 1860, "date_to": 1900}}},
}


def run_search(req: SearchRequest) -> list[Candidate]:
    if req.mode == "text":
        return search_text(req.query, filters=req.filters, top_k=req.top_k)
    if req.mode == "image":
        return search_images(text=req.query, filters=req.filters, top_k=req.top_k)
    return search_combined(req.query, filters=req.filters, top_k=req.top_k)


@app.post("/search", response_model=list[SearchResult])
def search(request: Request, req: SearchRequest = Body(openapi_examples=SEARCH_EXAMPLES)) -> list[SearchResult]:
    started = time.time()
    # nginx (the web page's server) tags each request it forwards with an id and its source; direct calls get an id here
    request_id = (request.headers.get("x-request-id") or uuid.uuid4().hex)[:6]
    source = "the web page, via nginx" if request.headers.get("x-request-source") == "web-page" else "a direct API call"
    years = (f", years {req.filters.date_from or '…'}–{req.filters.date_to or '…'}"
             if req.filters.date_from or req.filters.date_to else "")
    log("api", "REQUEST", f"POST /search from {source} (request {request_id})\n"
        f'brief "{req.query}" · mode {req.mode} · top {req.top_k}{years}')
    try:
        results = run_search(req)
    except RuntimeError as err:  # the search tools raise this when an index isn't built for DATA_VERSION
        log("api", "FAILED", f"request {request_id}: {err}", level="warning")
        raise HTTPException(status_code=503, detail=str(err))

    # Catalog check: never return a painting that isn't in our catalog
    out = [SearchResult(**c.model_dump(), artwork=CATALOG[c.artwork_id]) for c in results if c.artwork_id in CATALOG]
    dropped = f" ({len(results) - len(out)} not in the catalog, dropped)" if len(out) < len(results) else ""
    log("api", "SEARCH", f"request {request_id} -> {len(out)} results{dropped} in {duration(time.time() - started)}\n"
        + "\n".join(f"{i}. {r.artwork.title} ({r.artwork.artist or 'unknown'}, {r.artwork.date_display})  "
                    f"found by {' + '.join(r.found_by)}" for i, r in enumerate(out[:3], start=1)),
        request_id=request_id, query=req.query, mode=req.mode, returned=len(out))
    return out
