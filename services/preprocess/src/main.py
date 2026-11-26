"""Preprocess: raw records -> the Artwork catalog, images and a manifest. Owner: Alex.

Two sources, one catalog:
  AIC      the newest raw snapshot (data/raw/aic/<date>/records.jsonl), every record mapped to `Artwork`
  WikiArt  data/raw/wikiart/imagesinfo.csv, joined with the generated descriptions (services/describe, Kyle):
             WIKIART_SOURCE=none        no WikiArt rows (the default; data-v1 is AIC only)
             WIKIART_SOURCE=described   the paintings that have a description in data/descriptions/<DESC_VERSION>/
                                        (data-v2: desc-v1 = 10,660 paintings, 10% of every style)
             WIKIART_SOURCE=all         every painting in the CSV, description where one exists (data-v3, later)
           A WikiArt row has no curator text: description comes from desc-v1 (description_source "generated"),
           the genre goes into `subjects` so tag lookups find it, and the image is copied from the raw folder as
           images/wikiart-<n>.jpg (AIC images are images/<n>.jpg; the two id spaces overlap, hence the prefix).

Writes:
  data/processed/<DATA_VERSION>/artworks.parquet
  data/processed/<DATA_VERSION>/images/<id>.jpg           AIC, when DOWNLOAD_IMAGES=1 (reused from another built
                                                           version when it has the same file, else downloaded)
  data/processed/<DATA_VERSION>/images/wikiart-<id>.jpg   WikiArt, copied from data/raw/wikiart/images/
  data/processed/<DATA_VERSION>/manifest.json
"""

import hashlib
import html
import json
import os
import re
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
from polyhistor_schema import Artwork, paths
from polyhistor_schema.logging import duration, log

IIIF = "https://www.artic.edu/iiif/2/{image_id}/full/400,/0/default.jpg"
# WikiArt (the Painter by Numbers release) has no per-painting page in the CSV; the dataset is the source
WIKIART_SOURCE_URL = "https://www.kaggle.com/c/painter-by-numbers"


def wikiart_source() -> str:
    """WIKIART_SOURCE: none (default), described, or all. See the module docstring."""
    value = os.environ.get("WIKIART_SOURCE", "none").strip().lower()
    if value not in ("none", "described", "all"):
        raise SystemExit(f"WIKIART_SOURCE={value!r}: use none, described or all")
    return value


def desc_version() -> str:
    return os.environ.get("DESC_VERSION", "desc-v1")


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
    # fixture records are already in Artwork shape
    art = Artwork(**{**rec, "dataset_version": version}) if "artwork_id" in rec else map_aic_record(rec, version)
    if art.description and not art.description_source:
        art.description_source = "catalog"
    return art


# ---------------------------------------------------------------------------- WikiArt
def wikiart_csv():
    return paths.data_dir() / "raw" / "wikiart" / "imagesinfo.csv"


def wikiart_images():
    return paths.data_dir() / "raw" / "wikiart" / "images"


def descriptions_path():
    return paths.data_dir() / "descriptions" / desc_version() / "wikiart.jsonl"


def load_descriptions() -> dict[str, dict]:
    """desc-v1 records by artwork_id; empty (not an error) when the folder isn't there and WIKIART_SOURCE=all."""
    path = descriptions_path()
    if not path.exists():
        if wikiart_source() == "described":
            raise SystemExit(
                f"WIKIART_SOURCE=described needs {paths.show(path)}: get it with `make pull-data` "
                f"(DESC_VERSION={desc_version()})"
            )
        return {}
    out = {}
    for line in path.read_text().splitlines():
        if line.strip():
            rec = json.loads(line)
            if rec.get("description", "").strip():
                out[rec["artwork_id"]] = rec
    return out


def year_of(text: str | None) -> int | None:
    """The first four-digit year in a WikiArt date ("1955.0", "c.1880", "1884-86" -> 1884), or None."""
    m = re.search(r"\b(1[0-9]{3}|20[0-9]{2})\b", str(text or ""))
    return int(m.group(1)) if m else None


def date_display(text: str | None) -> str | None:
    text = str(text or "").strip()
    text = re.sub(r"\.0$", "", text)  # the CSV stores years as floats: "1955.0"
    return text or None


def map_wikiart_row(row: dict, desc: dict | None, version: str) -> Artwork:
    """One imagesinfo.csv row (+ its desc-v1 record, if any) -> Artwork, the same shape as the AIC rows."""
    stem = row["filename"].rsplit(".", 1)[0]
    year = year_of(row.get("date"))
    genre = (row.get("genre") or "").strip()
    return Artwork(
        artwork_id=f"wikiart:{stem}",
        source="wikiart",
        title=(row.get("title") or "").strip() or "Untitled",
        artist=(row.get("artist") or "").strip() or None,
        date_display=date_display(row.get("date")),
        date_start=year,
        date_end=year,
        medium=None,
        place_of_origin=None,
        style=(row.get("style") or "").strip() or None,
        subjects=[genre] if genre else [],
        description=desc["description"] if desc else None,
        description_source="generated" if desc else None,
        description_license=f"generated ({desc.get('prompt_version', desc_version())})" if desc else "n/a",
        image_url=None,  # the scans' terms are unclear: served locally only
        image_local_path=f"images/wikiart-{stem}.jpg",
        # US public domain by date for works first published before 1930 (the scans' own terms are unclear either
        # way); later or undated works may be in copyright. What the public showcase may show depends on this.
        rights_status=(
            "public_domain_by_date (scan terms unclear)" if year and year < 1930 else "unclear (may be in copyright)"
        ),
        source_url=WIKIART_SOURCE_URL,
        dataset_version=version,
    )


def wikiart_artworks(version: str) -> list[Artwork]:
    """The WikiArt rows for this version, per WIKIART_SOURCE; [] when none."""
    mode = wikiart_source()
    if mode == "none":
        return []
    if not wikiart_csv().exists():
        raise SystemExit(f"WIKIART_SOURCE={mode} needs {paths.show(wikiart_csv())}: get it with `make pull-data`")
    descriptions = load_descriptions()
    df = pd.read_csv(wikiart_csv(), dtype=str, keep_default_na=False)
    rows = df.to_dict(orient="records")
    out = []
    for row in rows:
        art_id = "wikiart:" + row["filename"].rsplit(".", 1)[0]
        desc = descriptions.get(art_id)
        if mode == "described" and not desc:
            continue
        out.append(map_wikiart_row(row, desc, version))
    log(
        "preprocess",
        "WIKIART",
        f"{len(out):,} of {len(rows):,} WikiArt paintings ({mode}; "
        f"{sum(1 for a in out if a.description):,} with a {desc_version()} description)",
    )
    return out


def copy_wikiart_images(artworks: list[Artwork]) -> int:
    """Copy each WikiArt painting's file from the raw folder into this version's images/ (skips existing ones)."""
    paths.images_dir().mkdir(parents=True, exist_ok=True)
    done, missing = 0, []
    for art in artworks:
        if art.source != "wikiart" or not art.image_local_path:
            continue
        target = paths.processed_dir() / art.image_local_path
        if target.exists():
            done += 1
            continue
        source = wikiart_images() / (art.artwork_id.split(":", 1)[1] + ".jpg")
        if source.exists():
            shutil.copyfile(source, target)
            done += 1
        else:
            missing.append(art.artwork_id)
    if missing:
        log(
            "preprocess",
            "WARNING",
            f"{len(missing)} WikiArt images not found under {paths.show(wikiart_images())}: "
            + ", ".join(missing[:5])
            + ("…" if len(missing) > 5 else ""),
            level="warning",
        )
    return done


def reuse_images(artworks: list[Artwork]) -> int:
    """AIC images we already have are copied, not downloaded again: the fixture's own (fixtures/images/, committed, so
    make fixture and CI need no download; AIC's image server refuses cloud machines such as CI's), then those of
    another built version (same file name)."""
    processed_root = paths.data_dir() / "processed"
    # Folders that hold images/<n>.jpg (image_local_path is "images/<n>.jpg"): the fixture's folder (next to its
    # records, FIXTURES_PATH), then the other built versions, newest first
    fixture_dir = Path(os.environ["FIXTURES_PATH"]).parent if os.environ.get("FIXTURES_PATH") else None
    others = [fixture_dir] if fixture_dir and (fixture_dir / "images").is_dir() else []
    if processed_root.is_dir():
        others += sorted(
            (p for p in processed_root.iterdir() if p.is_dir() and p != paths.processed_dir()), reverse=True
        )
    if not others:
        return 0
    paths.images_dir().mkdir(parents=True, exist_ok=True)
    reused = 0
    for art in artworks:
        if art.source != "aic" or not art.image_local_path:
            continue
        target = paths.processed_dir() / art.image_local_path
        if target.exists():
            continue
        for version_dir in others:
            candidate = version_dir / art.image_local_path
            if candidate.exists():
                shutil.copyfile(candidate, target)
                reused += 1
                break
    return reused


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
                except httpx.HTTPStatusError as err:
                    if (
                        400 <= err.response.status_code < 500
                    ):  # 403/404: AIC won't serve this image; retrying can't help
                        log(
                            "preprocess",
                            "NO IMAGE",
                            f"{art.artwork_id}: AIC answered {err.response.status_code} for "
                            f"{art.image_url}; the painting stays in the catalog without an image",
                            level="warning",
                        )
                        break
                    log(
                        "preprocess",
                        "RETRY",
                        f"{art.artwork_id}: image download failed (attempt {attempt + 1}): {err}",
                        level="warning",
                    )
                    time.sleep(2 * (attempt + 1))
                except httpx.HTTPError as err:
                    log(
                        "preprocess",
                        "RETRY",
                        f"{art.artwork_id}: image download failed (attempt {attempt + 1}): {err}",
                        level="warning",
                    )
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
    log(
        "preprocess",
        "START",
        f"reads the newest snapshot in {paths.show(paths.raw_dir(paths.raw_source()))}, "
        f"DOWNLOAD_IMAGES={os.environ.get('DOWNLOAD_IMAGES', '0')}",
    )
    paths.check_ingest_mode()
    raw_root = paths.raw_dir(paths.raw_source())  # data/raw/fixture for the fixture, data/raw/aic for real pulls
    snapshots = sorted(p for p in raw_root.iterdir() if p.is_dir()) if raw_root.is_dir() else []
    if not snapshots:
        raise SystemExit(f"No raw snapshot found under {raw_root}; run ingest first")
    snapshot = snapshots[-1]
    raw = [json.loads(line) for line in (snapshot / "records.jsonl").open() if line.strip()]

    aic = [to_artwork(rec, version) for rec in raw]
    wikiart = wikiart_artworks(version)
    artworks = aic + wikiart
    out_dir = paths.processed_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([a.model_dump() for a in artworks]).to_parquet(paths.catalog_path(), index=False)

    log(
        "preprocess",
        "CATALOG",
        f"{len(artworks):,} paintings ({len(aic):,} AIC from snapshot {snapshot.name}"
        + (f", {len(wikiart):,} WikiArt" if wikiart else "")
        + f") -> {paths.show(paths.catalog_path())}",
    )
    images = 0
    if os.environ.get("DOWNLOAD_IMAGES", "0") == "1":
        reused = reuse_images(aic)
        if reused:
            log("preprocess", "IMAGES", f"{reused:,} AIC images copied (the fixture's, or another built version's)")
        log("preprocess", "IMAGES", "downloading the AIC images not yet on disk, about 1 per second")
        images = download_images(aic)
    if wikiart:
        copied = copy_wikiart_images(wikiart)
        log("preprocess", "IMAGES", f"{copied:,} WikiArt images copied from {paths.show(wikiart_images())}")
        images += copied

    manifest = {
        "dataset_version": version,
        "source": paths.raw_source(),
        "raw_snapshot": snapshot.name,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "records": len(artworks),
        "records_by_source": {"aic": len(aic), "wikiart": len(wikiart)},
        "wikiart_source": wikiart_source(),
        "description_version": desc_version() if wikiart else None,
        "with_description": sum(1 for a in artworks if a.description),
        "with_generated_description": sum(1 for a in artworks if a.description_source == "generated"),
        "with_subjects": sum(1 for a in artworks if a.subjects),
        "images_downloaded": images,
        "catalog_sha256": sha256(paths.catalog_path()),
        "git_commit": os.environ.get("GIT_COMMIT", "unknown"),
    }
    paths.manifest_path().write_text(json.dumps(manifest, indent=2))
    log(
        "preprocess",
        "DONE",
        f"{len(artworks):,} paintings ({manifest['with_description']:,} with a description), "
        f"{images:,} images in {paths.show(paths.images_dir())} in {duration(time.time() - started)}\n"
        f"details: {paths.show(paths.manifest_path())} (counts, catalog checksum, git commit)",
        **manifest,
    )


if __name__ == "__main__":
    main()
