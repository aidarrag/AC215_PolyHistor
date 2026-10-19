"""Ingest: pull public-domain AIC paintings into an untouched raw snapshot. Owner: Alex.

INGEST_MODE=fixture (default): copy fixtures/artworks_sample.jsonl (50 real paintings, see
    services/preprocess/src/build_fixture.py).
INGEST_MODE=aic: fetch from the AIC search API, up to MAX_RECORDS (default 2000).

Output: data/raw/aic/<snapshot-date>/records.jsonl  (one JSON record per line, as received)
        The fixture goes to data/raw/fixture/<snapshot-date>/ instead, and only into DATA_VERSION=fixture
        (paths.check_ingest_mode), so it never mixes with the DVC-versioned real snapshots.

How the real pull pages through AIC
  AIC refuses (403) anonymous searches that page past the first 1,000 results, so the pull never pages:
  every request is "page 1, sorted by id, id greater than the last id already saved" (keyset pagination).
  As of Oct 2026 the filter below matches 1,874 paintings, so data-v1 is the whole set.

  Two passes keep the most useful records first if MAX_RECORDS is smaller than the match count:
  paintings WITH a catalog description (the RAG side needs text), then those without.

Resuming, as in the mega-pipeline tutorial's steps: each response is saved to
  raw/aic/<snapshot>/pages/<pass>-NNN.json as it arrives. A rerun with the same SNAPSHOT_DATE continues
  after the last saved id, then rebuilds records.jsonl from the saved pages. Failed requests retry with
  exponential backoff (the llm-rag tutorial's pattern).
"""

import json
import os
import shutil
import time
from datetime import date
from pathlib import Path

from polyhistor_schema import paths
from polyhistor_schema.logging import duration, log

AIC_SEARCH_URL = "https://api.artic.edu/api/v1/artworks/search"
AIC_FIELDS = [
    "id", "title", "artist_title", "date_display", "date_start", "date_end",
    "medium_display", "place_of_origin", "style_title", "subject_titles", "theme_titles",
    "description", "image_id", "is_public_domain", "exhibition_history", "inscriptions",
]
AIC_FILTER = [
    {"term": {"artwork_type_title.keyword": "Painting"}},
    {"term": {"is_public_domain": True}},
    {"exists": {"field": "image_id"}},
]
HAS_DESCRIPTION = {"exists": {"field": "description"}}
PASSES = ["described", "undescribed"]          # fetched in this order
PAGE_SIZE = 100                                 # AIC maximum per request
REQUEST_DELAY = 1.1                             # AIC: about 1 request/second for scrapers, no parallel runs


def pass_query(name: str, after_id: int | None = None) -> dict:
    """The AIC filter for one pass, optionally restricted to ids after after_id."""
    query = {"bool": {"filter": list(AIC_FILTER)}}
    if name == "described":
        query["bool"]["filter"].append(HAS_DESCRIPTION)
    else:
        query["bool"]["must_not"] = [HAS_DESCRIPTION]
    if after_id is not None:
        query["bool"]["filter"].append({"range": {"id": {"gt": after_id}}})
    return query


def post_with_retry(client, body: dict, max_retries: int = 5, retry_delay: float = 5.0) -> dict:
    """POST to the AIC search API. Retries 429/5xx/network errors with exponential backoff, and a 403 twice
    (it can be a temporary block). Any other error stops the run and prints AIC's own message."""
    import httpx

    for attempt in range(max_retries + 1):
        try:
            resp = client.post(AIC_SEARCH_URL, json=body)
            if resp.status_code == 200:
                return resp.json()
            reason = f"HTTP {resp.status_code}: {resp.text[:300]}"
            retryable = resp.status_code in (429, 500, 502, 503, 504) or (resp.status_code == 403 and attempt < 2)
        except httpx.TransportError as err:
            reason, retryable = f"{type(err).__name__}: {err}", True
        if not retryable or attempt == max_retries:
            raise SystemExit(f"AIC request failed ({reason}). Saved pages are kept; rerun to resume.")
        wait = retry_delay * 2**attempt
        log("ingest", "RETRY", f"AIC request failed ({reason}); retry {attempt + 1} in {wait:.0f} s", level="warning")
        time.sleep(wait)
    raise SystemExit("unreachable")


def saved_pages(pages_dir: Path, name: str) -> list[Path]:
    return sorted(pages_dir.glob(f"{name}-*.json"))


def fetch_pass(client, pages_dir: Path, name: str, want: int) -> int:
    """Fetch up to `want` records for one pass, continuing after the pages already on disk."""
    total = post_with_retry(client, {"query": pass_query(name), "limit": 0})["pagination"]["total"]
    files = saved_pages(pages_dir, name)
    have, last_id = 0, None
    for f in files:
        data = json.loads(f.read_text()).get("data", [])
        have += len(data)
        if data:
            last_id = max(r["id"] for r in data)
    target = min(total, want)
    log("ingest", "FETCH", f"{name} paintings: {total:,} match on AIC, fetching {target:,} ({have:,} already saved)")

    page_no = len(files)
    while have < target:
        body = {"query": pass_query(name, last_id), "sort": [{"id": "asc"}],
                "fields": AIC_FIELDS, "limit": min(PAGE_SIZE, target - have), "page": 1}
        data = post_with_retry(client, body).get("data", [])
        if not data:
            break                               # nothing left after last_id
        page_no += 1
        page_file = pages_dir / f"{name}-{page_no:03d}.json"
        tmp = page_file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"data": data}))
        tmp.rename(page_file)                   # never leave a half-written page behind
        have += len(data)
        last_id = max(r["id"] for r in data)
        log("ingest", "FETCH", f"{name} paintings: page {page_no}, {have:,} of {target:,} saved")
        time.sleep(REQUEST_DELAY)
    return have


def fetch_aic(snapshot_dir: Path, max_records: int) -> int:
    """Fetch up to max_records into snapshot_dir/pages/, then write snapshot_dir/records.jsonl
    (descriptions first, deduplicated by id, capped). Returns the record count."""
    import httpx

    pages_dir = snapshot_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    headers = {"AIC-User-Agent": os.environ.get("AIC_USER_AGENT", "polyhistor-ac215")}
    remaining = max_records
    with httpx.Client(timeout=60, headers=headers) as client:
        for name in PASSES:
            if remaining <= 0:
                break
            remaining -= fetch_pass(client, pages_dir, name, remaining)

    seen, count = set(), 0
    with (snapshot_dir / "records.jsonl").open("w") as out:
        for name in PASSES:
            for page_file in saved_pages(pages_dir, name):
                for rec in json.loads(page_file.read_text()).get("data", []):
                    if rec["id"] in seen or count >= max_records:
                        continue
                    seen.add(rec["id"])
                    out.write(json.dumps(rec) + "\n")
                    count += 1
    return count


def main() -> None:
    started = time.time()
    # Once a DATA_VERSION is frozen, its raw pull is no longer needed: don't hit AIC again
    if paths.manifest_path().exists() and not paths.force_rebuild():
        log("ingest", "SKIPPED", f"{paths.data_version()} is already built ({paths.show(paths.manifest_path())} exists)")
        return
    log("ingest", "START", f"INGEST_MODE={paths.ingest_mode()}: "
        + ("pull from the AIC search API" if paths.ingest_mode() == "aic" else "copy the 50 committed fixture paintings"))

    mode = paths.ingest_mode()
    paths.check_ingest_mode()
    snapshot = os.environ.get("SNAPSHOT_DATE") or date.today().isoformat()  # empty counts as unset
    out_dir = paths.raw_dir(paths.raw_source()) / snapshot
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "records.jsonl"

    if mode == "fixture":
        shutil.copyfile(paths.fixtures_path(), out_path)
        count = sum(1 for _ in out_path.open())
    elif mode == "aic":
        count = fetch_aic(out_dir, int(os.environ.get("MAX_RECORDS") or 2000))
    else:
        raise SystemExit(f"Unknown INGEST_MODE={mode}")

    log("ingest", "DONE", f"{count:,} raw records -> {paths.show(out_path)} in {duration(time.time() - started)}",
        records=count, snapshot=snapshot)


if __name__ == "__main__":
    main()
