"""Ingest: pull public-domain AIC paintings into an untouched raw snapshot. Owner: Alex.

INGEST_MODE=fixture (default until the real pull works): copy fixtures/artworks_sample.jsonl.
INGEST_MODE=aic: page through the AIC search API (starter code below, finish and test it).

Output: data/raw/aic/<snapshot-date>/records.jsonl  (one JSON record per line, as received)
"""

import json
import os
import shutil
import time
from datetime import date

from polyhistor_schema import paths
from polyhistor_schema.logging import log

AIC_SEARCH_URL = "https://api.artic.edu/api/v1/artworks/search"
AIC_FIELDS = [
    "id", "title", "artist_title", "date_display", "date_start", "date_end",
    "medium_display", "place_of_origin", "style_title", "subject_titles", "theme_titles",
    "description", "image_id", "is_public_domain", "exhibition_history", "inscriptions",
]


def fetch_aic(out_file) -> int:
    """Starter for Alex: public-domain paintings that have an image, 100 per page (~20 pages)."""
    import httpx

    headers = {"AIC-User-Agent": os.environ.get("AIC_USER_AGENT", "polyhistor-ac215")}
    query = {"bool": {"filter": [
        {"term": {"artwork_type_title.keyword": "Painting"}},
        {"term": {"is_public_domain": True}},
        {"exists": {"field": "image_id"}},
    ]}}
    count, page = 0, 1
    with httpx.Client(timeout=30, headers=headers) as client:
        while True:
            body = {"query": query, "fields": AIC_FIELDS, "limit": 100, "page": page}
            resp = client.post(AIC_SEARCH_URL, json=body)
            resp.raise_for_status()
            payload = resp.json()
            for rec in payload["data"]:
                out_file.write(json.dumps(rec) + "\n")
                count += 1
            log("ingest", page=page, fetched_so_far=count)
            if page >= payload["pagination"]["total_pages"]:
                return count
            page += 1
            time.sleep(1.1)  # stay well under AIC's 60 requests/minute


def main() -> None:
    # Once a DATA_VERSION is frozen, its raw pull is no longer needed: don't hit AIC again
    if paths.manifest_path().exists() and not paths.force_rebuild():
        log("ingest", status="skipped", reason=f"{paths.data_version()} already built; FORCE_REBUILD=1 to redo")
        return

    mode = os.environ.get("INGEST_MODE", "fixture")
    snapshot = os.environ.get("SNAPSHOT_DATE", date.today().isoformat())
    out_dir = paths.raw_dir("aic") / snapshot
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "records.jsonl"

    if mode == "fixture":
        shutil.copyfile(paths.fixtures_path(), out_path)
        count = sum(1 for _ in out_path.open())
    elif mode == "aic":
        with out_path.open("w") as f:
            count = fetch_aic(f)
    else:
        raise SystemExit(f"Unknown INGEST_MODE={mode}")

    log("ingest", mode=mode, snapshot=snapshot, fetched=count, out=str(out_path))


if __name__ == "__main__":
    main()
