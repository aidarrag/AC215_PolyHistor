"""Build the shared test fixture: ~50 real AIC paintings in Artwork shape. Owner: Alex.

Why: every downstream step (Andrew's image index, Benedict's text index, Kyle's search, the API)
can run on this small, fixed, committed dataset in about a minute, without the full data-v1 pull,
GCP credentials or DVC. It is the same idea as the books committed in the llm-rag tutorial's
input-datasets/ folder.

What it picks (deterministic, so a rerun gives the same fixture unless AIC changes its data):
  * ANCHORS: paintings the README and demos refer to by id (e.g. "rainy Paris street" -> 20684).
  * The rest spread across DATE_BINS, so search has old and new, European and not, to rank.
    Within a bin, records with a description and AIC "boosted" (highlighted) works come first.

Every record goes through map_aic_record(), the same mapping the real pipeline uses, so the fixture
cannot drift from data-v1. Records without a description or image are skipped.

Run (needs network, no credentials):
    cd services/preprocess
    uv run --env-file ../../.env python -m src.build_fixture            # writes fixtures/artworks_sample.jsonl
    uv run python -m src.build_fixture --size 50 --out /tmp/check.jsonl  # try without overwriting

Then test the pipeline on it:  make fixture   (from the repo root)
"""

import argparse
import os
import time
from pathlib import Path

from polyhistor_schema import paths
from polyhistor_schema.logging import log

from src.main import map_aic_record

AIC_API = "https://api.artic.edu/api/v1"
# Keep in sync with services/ingest/src/main.py AIC_FIELDS (the fields map_aic_record reads)
AIC_FIELDS = [
    "id",
    "title",
    "artist_title",
    "date_display",
    "date_start",
    "date_end",
    "medium_display",
    "place_of_origin",
    "style_title",
    "subject_titles",
    "theme_titles",
    "description",
    "image_id",
    "is_public_domain",
]
# Same filter as the real pull in services/ingest: public-domain paintings that have an image
BASE_FILTER = [
    {"term": {"artwork_type_title.keyword": "Painting"}},
    {"term": {"is_public_domain": True}},
    {"exists": {"field": "image_id"}},
]
# Works the README / demos use by name. Caillebotte, Paris Street; Rainy Day and Seurat, La Grande Jatte.
ANCHORS = [20684, 27992]
# (label, date_start >= lo, date_start < hi). None = open-ended.
DATE_BINS = [
    ("before 1400", None, 1400),
    ("1400s", 1400, 1500),
    ("1500s", 1500, 1600),
    ("1600s", 1600, 1700),
    ("1700s", 1700, 1800),
    ("1800-1849", 1800, 1850),
    ("1850-1879", 1850, 1880),
    ("1880-1899", 1880, 1900),
    ("1900 and later", 1900, None),
]
REQUEST_DELAY = 1.1  # AIC: at most ~1 request/second, no parallel scrapers


def client():
    import httpx

    agent = os.environ.get("AIC_USER_AGENT", "polyhistor-ac215")
    return httpx.Client(timeout=30, headers={"AIC-User-Agent": agent})


def request(http, method: str, url: str, **kwargs) -> dict:
    """One API call with retry and exponential backoff (as in the llm-rag tutorial's cli.py)."""
    for attempt in range(5):
        resp = http.request(method, url, **kwargs)
        if resp.status_code == 200:
            time.sleep(REQUEST_DELAY)
            return resp.json()
        wait = 5 * 2**attempt
        log("build_fixture", level="warning", status=resp.status_code, body=resp.text[:200], retry_in=wait)
        time.sleep(wait)
    resp.raise_for_status()
    return {}


def fetch_anchors(http) -> list[dict]:
    payload = request(
        http, "GET", f"{AIC_API}/artworks", params={"ids": ",".join(map(str, ANCHORS)), "fields": ",".join(AIC_FIELDS)}
    )
    return payload.get("data", [])


def fetch_bin(http, lo: int | None, hi: int | None, n: int) -> list[dict]:
    """Up to n candidates from one date range; scored so works with a description and boosted works come first."""
    date_range = {k: v for k, v in (("gte", lo), ("lt", hi)) if v is not None}
    query = {
        "bool": {
            "filter": BASE_FILTER + [{"range": {"date_start": date_range}}],
            "should": [
                {"exists": {"field": "description"}},
                {"term": {"is_boosted": True}},
            ],
        }
    }
    body = {"query": query, "fields": AIC_FIELDS, "limit": min(100, n * 4), "page": 1}
    return request(http, "POST", f"{AIC_API}/artworks/search", json=body).get("data", [])


def usable(rec: dict) -> bool:
    return bool(rec.get("image_id") and rec.get("description") and rec.get("is_public_domain"))


def build(size: int) -> list[dict]:
    per_bin = max(1, (size - len(ANCHORS)) // len(DATE_BINS))
    chosen: dict[int, dict] = {}
    with client() as http:
        for rec in fetch_anchors(http):
            if usable(rec):
                chosen[rec["id"]] = rec
        log("build_fixture", stage="anchors", kept=len(chosen), wanted=len(ANCHORS))

        leftovers: list[dict] = []
        for label, lo, hi in DATE_BINS:
            candidates = [r for r in fetch_bin(http, lo, hi, per_bin) if usable(r) and r["id"] not in chosen]
            for rec in candidates[:per_bin]:
                chosen[rec["id"]] = rec
            leftovers += candidates[per_bin:]
            log("build_fixture", stage="bin", bin=label, kept=min(per_bin, len(candidates)), available=len(candidates))

        # Top up from the bins that had more than their share (e.g. thin early centuries)
        for rec in leftovers:
            if len(chosen) >= size:
                break
            chosen.setdefault(rec["id"], rec)

    return list(chosen.values())[:size]


def main() -> None:
    parser = argparse.ArgumentParser(description="Build fixtures/artworks_sample.jsonl from real AIC records")
    parser.add_argument("--size", type=int, default=50, help="number of paintings (default 50)")
    parser.add_argument("--out", type=Path, default=paths.fixtures_path(), help="output JSONL path")
    args = parser.parse_args()

    raw = build(args.size)
    artworks = [map_aic_record(rec, version="fixture") for rec in raw]
    artworks.sort(key=lambda a: (a.date_start is None, a.date_start or 0, a.artwork_id))

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w") as f:
        for a in artworks:
            f.write(a.model_dump_json() + "\n")

    years = [a.date_start for a in artworks if a.date_start is not None]
    log(
        "build_fixture",
        status="done",
        out=str(args.out),
        records=len(artworks),
        with_description=sum(1 for a in artworks if a.description),
        with_image_url=sum(1 for a in artworks if a.image_url),
        anchors_present=[f"aic:{i}" for i in ANCHORS if any(a.artwork_id == f"aic:{i}" for a in artworks)],
        year_range=[min(years), max(years)] if years else None,
        places=sorted({a.place_of_origin for a in artworks if a.place_of_origin}),
    )
    if len(artworks) < args.size:
        log(
            "build_fixture",
            level="warning",
            message=f"only {len(artworks)} usable records; see the per-bin counts above",
        )


if __name__ == "__main__":
    main()
