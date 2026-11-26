"""PolyHistor API: Kyle's search tools over HTTP. Owner: Moksha.

Endpoints
  GET  /health                  status, data and model versions, catalog size
  GET  /artworks?artist=&...    exact lookups by artist, title, style, tag and years -> list[ArtworkWithTags]
  GET  /artworks/{id}           one full Artwork record
  GET  /artworks/{id}/tags      its LLM tags (404 if it has none)
  GET  /artworks/{id}/similar   paintings that look like it (CLIP) -> list[SearchResult]
  POST /artworks/neighbours     {artwork_ids, k}: for each, the k most alike among them (CLIP) (the agents' orchestrator)
  POST /search                  SearchRequest -> list[SearchResult]
  GET  /images/<id>.jpg         the painting images from the dataset (an Artwork's image_local_path, under /)

Reads DATA_VERSION's catalog and its tags (data/tags/<TAGS_VERSION>/) at startup and searches its two indexes, so
both must be built (make run) or pulled (make pull-data) first. Interactive docs: http://localhost:8000/docs
"""

# macOS: CLIP (torch) and FAISS each bundle an OpenMP runtime, and two in one process crash. This restarts the process
# once so they share one, so it must run first, before serving anything. Linux and Docker: returns at once.
from polyhistor_clip import use_one_openmp_on_macos

use_one_openmp_on_macos()

import json
import time
import uuid

import pandas as pd
from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.staticfiles import StaticFiles
from polyhistor_schema import (
    Artwork,
    ArtworkWithTags,
    Candidate,
    PaintingTags,
    SearchFilters,
    SearchRequest,
    SearchResult,
    Versions,
    paths,
)
from polyhistor_schema.logging import duration, log, versions
from polyhistor_search import search_combined, search_images, search_text
from polyhistor_search.images import neighbours as image_neighbours
from polyhistor_search.images import warm_up as warm_up_images
from polyhistor_search.text import warm_up as warm_up_text

app = FastAPI(title="PolyHistor API", version="0.1.0")


def load_catalog() -> dict[str, Artwork]:
    if not paths.catalog_path().exists():
        raise SystemExit(
            f"No catalog at {paths.catalog_path()}: get {paths.data_version()} with `make pull-data` "
            "(or run the fixture with `make fixture`)"
        )
    df = pd.read_parquet(paths.catalog_path())
    return {a.artwork_id: a for a in (Artwork.from_row(r) for r in df.to_dict(orient="records"))}


def load_tags() -> dict[str, PaintingTags]:
    """Every catalog painting's tags from data/tags/<TAGS_VERSION>/*.jsonl; empty (not an error) if there are none."""
    tags = {}
    for path in sorted(paths.tags_dir().glob("*.jsonl")):
        for line in path.read_text().splitlines():
            row = json.loads(line)
            if row.get("artwork_id") in CATALOG:
                tags[row["artwork_id"]] = PaintingTags(**row)
    return tags


_started = time.time()
CATALOG = load_catalog()
log("api", "START", f"catalog: {len(CATALOG):,} paintings from {paths.show(paths.catalog_path())}")
TAGS = load_tags()
log(
    "api",
    "START",
    f"tags: {len(TAGS):,} of {len(CATALOG):,} paintings from {paths.show(paths.tags_dir())}",
    level="info" if TAGS else "warning",
)

# Load both models and indexes now (weights are baked into the image), so the first search doesn't wait. If an index
# isn't built or ChromaDB isn't answering yet, log it and carry on: the first search retries, and answers 503 if the
# index really is missing.
for name, warm_up in (("images", warm_up_images), ("text", warm_up_text)):
    try:
        warm_up()
    except Exception as err:
        log(
            "api",
            "WARNING",
            f"{name} index not loaded yet ({str(err)[:200]}); the first search retries",
            level="warning",
        )
log(
    "api",
    "READY",
    f"started in {duration(time.time() - _started)}; serving on port 8000 (git {versions()['git_commit']})",
)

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


def _tag_terms(a: Artwork) -> list[str]:
    """Everything a tag lookup matches: the painting's tags plus the catalog's own subject terms and style."""
    t = TAGS.get(a.artwork_id)
    terms = [*a.subjects, a.style or ""]
    if t:
        terms += [*t.subjects, *t.themes, *t.context, t.place or "", t.period or "", t.mood or "", t.object_type or ""]
    return [s.lower() for s in terms if s]


@app.get("/artworks", response_model=list[ArtworkWithTags])
def find_artworks(
    artist: str | None = None,
    title: str | None = None,
    style: str | None = None,
    tag: str | None = None,
    date_from: int | None = None,
    date_to: int | None = None,
    limit: int = Query(default=20, ge=1, le=100),
) -> list[ArtworkWithTags]:
    """Exact lookups, for when you know what you want: every filter given must match (case-insensitive, part of the
    word is enough). `tag` matches the painting's LLM tags (subjects, themes, context, place, period, mood) and the
    catalog's subject terms. Years filter on the start year, like search."""
    if not any([artist, title, style, tag, date_from is not None, date_to is not None]):
        raise HTTPException(
            status_code=422, detail="give at least one of artist, title, style, tag, date_from, date_to"
        )
    filters = SearchFilters(date_from=date_from, date_to=date_to)
    out = []
    for a in CATALOG.values():
        if artist and artist.lower() not in (a.artist or "").lower():
            continue
        if title and title.lower() not in a.title.lower():
            continue
        if style and style.lower() not in (a.style or "").lower():
            continue
        if tag and not any(tag.lower() in term for term in _tag_terms(a)):
            continue
        if (filters.date_from is not None or filters.date_to is not None) and (
            a.date_start is None
            or (filters.date_from is not None and a.date_start < filters.date_from)
            or (filters.date_to is not None and a.date_start > filters.date_to)
        ):
            continue
        out.append(ArtworkWithTags(**a.model_dump(), tags=TAGS.get(a.artwork_id)))
        if len(out) == limit:
            break
    log(
        "api",
        "FIND",
        f"artist={artist} title={title} style={style} tag={tag} years={date_from}–{date_to} -> {len(out)} paintings",
    )
    return out


@app.get("/artworks/{artwork_id}", response_model=Artwork)
def get_artwork(artwork_id: str) -> Artwork:
    if artwork_id not in CATALOG:
        raise HTTPException(status_code=404, detail=f"{artwork_id} is not in the catalog")
    return CATALOG[artwork_id]


@app.get("/artworks/{artwork_id}/tags", response_model=PaintingTags)
def get_tags(artwork_id: str) -> PaintingTags:
    if artwork_id not in TAGS:
        raise HTTPException(status_code=404, detail=f"{artwork_id} has no tags in {paths.show(paths.tags_dir())}")
    return TAGS[artwork_id]


@app.post("/artworks/neighbours")
def artwork_neighbours(
    body: dict = Body(examples=[{"artwork_ids": ["aic:20684", "aic:81551", "aic:16571"], "k": 2}]),
) -> dict[str, list[tuple[str, float]]]:
    """For each painting, the k others in the list whose images look most alike: {id: [[other_id, cosine], ...]}."""
    ids, k = body.get("artwork_ids") or [], int(body.get("k", 3))
    if not isinstance(ids, list) or not 1 <= k <= 20 or len(ids) > 200:
        raise HTTPException(status_code=422, detail="artwork_ids: a list of up to 200 ids; k: 1 to 20")
    try:
        return image_neighbours(ids, k)
    except RuntimeError as err:  # no image index built for DATA_VERSION
        raise HTTPException(status_code=503, detail=str(err)) from err


@app.get("/artworks/{artwork_id}/similar", response_model=list[SearchResult])
def similar_artworks(artwork_id: str, top_k: int = Query(default=10, ge=1, le=50)) -> list[SearchResult]:
    """Paintings that look like this one: its CLIP image vector against every other painting's."""
    if artwork_id not in CATALOG:
        raise HTTPException(status_code=404, detail=f"{artwork_id} is not in the catalog")
    try:
        results = search_images(artwork_id=artwork_id, top_k=top_k)
    except RuntimeError as err:  # no image index built for DATA_VERSION
        raise HTTPException(status_code=503, detail=str(err)) from err
    except ValueError as err:  # the painting has no image vector
        raise HTTPException(status_code=404, detail=str(err)) from err
    return [SearchResult(**c.model_dump(), artwork=CATALOG[c.artwork_id]) for c in results if c.artwork_id in CATALOG]


# What /docs pre-fills under "Try it out". Without these, Swagger invents "date_from": 0, "date_to": 0 (only paintings
# dated year 0 or earlier), so the example request returns nothing.
SEARCH_EXAMPLES = {
    "brief": {"summary": "A brief", "value": {"query": "rainy Paris street", "mode": "combined", "top_k": 10}},
    "dated": {
        "summary": "A brief with a date range",
        "value": {
            "query": "people at leisure by the water",
            "top_k": 10,
            "filters": {"date_from": 1860, "date_to": 1900},
        },
    },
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
    years = (
        f", years {req.filters.date_from or '…'}–{req.filters.date_to or '…'}"
        if req.filters.date_from or req.filters.date_to
        else ""
    )
    log(
        "api",
        "REQUEST",
        f"POST /search from {source} (request {request_id})\n"
        f'brief "{req.query}" · mode {req.mode} · top {req.top_k}{years}',
    )
    try:
        results = run_search(req)
    except RuntimeError as err:  # the search tools raise this when an index isn't built for DATA_VERSION
        log("api", "FAILED", f"request {request_id}: {err}", level="warning")
        raise HTTPException(status_code=503, detail=str(err)) from err

    # Catalog check: never return a painting that isn't in our catalog
    out = [SearchResult(**c.model_dump(), artwork=CATALOG[c.artwork_id]) for c in results if c.artwork_id in CATALOG]
    dropped = f" ({len(results) - len(out)} not in the catalog, dropped)" if len(out) < len(results) else ""
    log(
        "api",
        "SEARCH",
        f"request {request_id} -> {len(out)} results{dropped} in {duration(time.time() - started)}\n"
        + "\n".join(
            f"{i}. {r.artwork.title} ({r.artwork.artist or 'unknown'}, {r.artwork.date_display})  "
            f"found by {' + '.join(r.found_by)}"
            for i, r in enumerate(out[:3], start=1)
        ),
        request_id=request_id,
        query=req.query,
        mode=req.mode,
        returned=len(out),
    )
    return out
