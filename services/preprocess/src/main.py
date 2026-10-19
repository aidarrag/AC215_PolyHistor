"""Preprocess: raw AIC records -> the Artwork catalog, images and a manifest. Owner: Alex.

Reads the newest raw snapshot, maps every record to `Artwork`, and writes:
  data/processed/<DATA_VERSION>/artworks.parquet
  data/processed/<DATA_VERSION>/images/<id>.jpg      (when DOWNLOAD_IMAGES=1)
  data/processed/<DATA_VERSION>/manifest.json
"""

import hashlib
import html
import json
import os
import re
import time
from datetime import datetime, timezone

import pandas as pd

from polyhistor_schema import Artwork, paths
from polyhistor_schema.logging import duration, log

IIIF = "https://www.artic.edu/iiif/2/{image_id}/full/400,/0/default.jpg"


def clean_html(text: str | None) -> str | None:
    if not text:
        return None
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text))).strip() or None


def map_aic_record(rec: dict, version: str) -> Artwork:
    """Starter mapping from an AIC API record to Artwork. Alex: check every field against real data."""
    aic_id = rec["id"]
    image_id = rec.get("image_id")
    return Artwork(
        artwork_id=f"aic:{aic_id}",
        title=rec.get("title") or "Untitled",
        artist=rec.get("artist_title"),
        date_display=rec.get("date_display"),
        date_start=rec.get("date_start"),
        date_end=rec.get("date_end"),
        medium=rec.get("medium_display"),
        place_of_origin=rec.get("place_of_origin"),
        style=rec.get("style_title"),
        subjects=sorted(set((rec.get("subject_titles") or []) + (rec.get("theme_titles") or []))),
        description=clean_html(rec.get("description")),
        image_url=IIIF.format(image_id=image_id) if image_id else None,
        image_local_path=f"images/{aic_id}.jpg" if image_id else None,
        source_url=f"https://www.artic.edu/artworks/{aic_id}",
        dataset_version=version,
    )


def to_artwork(rec: dict, version: str) -> Artwork:
    if "artwork_id" in rec:  # fixture records are already in Artwork shape
        return Artwork(**{**rec, "dataset_version": version})
    return map_aic_record(rec, version)


def download_images(artworks: list[Artwork]) -> int:
    """About one image per second; skips files that already exist, so reruns are cheap."""
    import httpx

    headers = {"AIC-User-Agent": os.environ.get("AIC_USER_AGENT", "polyhistor-ac215")}
    paths.images_dir().mkdir(parents=True, exist_ok=True)
    done = 0
    with httpx.Client(timeout=30, headers=headers, follow_redirects=True) as client:
        for art in artworks:
            if not art.image_url or not art.image_local_path:
                continue
            target = paths.processed_dir() / art.image_local_path
            if target.exists():
                done += 1
                continue
            for attempt in range(3):
                try:
                    resp = client.get(art.image_url)
                    resp.raise_for_status()
                    target.write_bytes(resp.content)
                    done += 1
                    break
                except httpx.HTTPError as err:
                    log("preprocess", "RETRY", f"{art.artwork_id}: image download failed (attempt {attempt + 1}): {err}",
                        level="warning")
                    time.sleep(2 * (attempt + 1))
            time.sleep(1.0)
    return done


def sha256(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    started = time.time()
    version = paths.data_version()
    # A version is frozen once its manifest exists: never overwrite it by accident
    if paths.manifest_path().exists() and not paths.force_rebuild():
        log("preprocess", "SKIPPED", f"{version} is already built ({paths.show(paths.manifest_path())} exists)")
        return
    log("preprocess", "START", f"reads the newest snapshot in {paths.show(paths.raw_dir(paths.raw_source()))}, "
        f"DOWNLOAD_IMAGES={os.environ.get('DOWNLOAD_IMAGES', '0')}")
    paths.check_ingest_mode()
    raw_root = paths.raw_dir(paths.raw_source())  # data/raw/fixture for the fixture, data/raw/aic for real pulls
    snapshots = sorted(p for p in raw_root.iterdir() if p.is_dir()) if raw_root.is_dir() else []
    if not snapshots:
        raise SystemExit(f"No raw snapshot found under {raw_root}; run ingest first")
    snapshot = snapshots[-1]
    raw = [json.loads(line) for line in (snapshot / "records.jsonl").open() if line.strip()]

    artworks = [to_artwork(rec, version) for rec in raw]
    out_dir = paths.processed_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([a.model_dump() for a in artworks]).to_parquet(paths.catalog_path(), index=False)

    log("preprocess", "CATALOG", f"{len(artworks):,} paintings from snapshot {snapshot.name} -> {paths.show(paths.catalog_path())}")
    if os.environ.get("DOWNLOAD_IMAGES", "0") == "1":
        log("preprocess", "IMAGES", f"downloading {sum(1 for a in artworks if a.image_url):,} images, about 1 per second")
    images = download_images(artworks) if os.environ.get("DOWNLOAD_IMAGES", "0") == "1" else 0

    manifest = {
        "dataset_version": version,
        "source": paths.raw_source(),
        "raw_snapshot": snapshot.name,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "records": len(artworks),
        "with_description": sum(1 for a in artworks if a.description),
        "with_subjects": sum(1 for a in artworks if a.subjects),
        "images_downloaded": images,
        "catalog_sha256": sha256(paths.catalog_path()),
        "git_commit": os.environ.get("GIT_COMMIT", "unknown"),
    }
    paths.manifest_path().write_text(json.dumps(manifest, indent=2))
    log("preprocess", "DONE", f"{len(artworks):,} paintings ({manifest['with_description']:,} with a description), "
        f"{images:,} images in {paths.show(paths.images_dir())} in {duration(time.time() - started)}\n"
        f"details: {paths.show(paths.manifest_path())} (counts, catalog checksum, git commit)", **manifest)


if __name__ == "__main__":
    main()
