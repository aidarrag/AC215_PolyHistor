"""Build the JSON the metadata viewer reads. Owner: Alex.

Joins, for DATA_VERSION:
  data/processed/<v>/artworks.parquet      the AIC catalog (every painting, tagged or not)
  data/tags/<prompt>/aic-<v>.jsonl         LLM tags for AIC paintings (make tag SOURCE=aic)
  data/raw/wikiart/imagesinfo.csv          WikiArt metadata, if present
  data/tags/<prompt>/wikiart-wikiart.jsonl LLM tags for WikiArt, if present (only tagged WikiArt rows are
                                           included, so the file stays small enough for a browser)
into data/viewer/<v>.json (git-ignored like all data; rebuild any time).

TAGS picks which tags the Paintings page shows (default: the newest full run in data/tags/, e.g. tags-v2c):
  TAGS=tags-v2a               data/tags/tags-v2a/<source>-....jsonl, a full run with that prompt
  TAGS=eval/tags-v2a/run-1    one eval run (make tag-eval): only the 40 eval paintings are tagged

The EDA page (eda.html) shows reports/ms3/eda/eda-<v>.html from make eda.
It also writes data/viewer/versions-<v>.json for the "Tag versions" page (versions.html): every set of tags
on disk side by side (tags-v1, full runs in data/tags/<prompt>/, each eval run in data/tag_eval/), for the
paintings tagged by at least two of them, plus the eval set's expected answers.

Run from the repo root with:  make viewer   (or make viewer TAGS=eval/tags-v2a/run-1)
Teammates: make pull-data first, so data/ has the catalog, images and tags.
"""

import json
import os
from collections import Counter
from datetime import UTC, datetime

import pandas as pd
from polyhistor_schema import Artwork, paths
from polyhistor_schema.logging import log

DESCRIPTION_CHARS = 700  # enough to read in the viewer; the full text stays in the catalog


def newest_full_run() -> str:
    """The highest prompt version with a full run in data/tags/<prompt>/ (e.g. tags-v2c)."""
    tags_dir = paths.data_dir() / "tags"
    runs = (
        [d.name for d in tags_dir.glob("tags-*") if d.is_dir() and any(d.glob("*.jsonl"))] if tags_dir.exists() else []
    )
    return max(runs, default="tags-v1")


TAGS = os.environ.get("TAGS") or newest_full_run()


def tags_file(source: str):
    """Same layout as services/tag (tags_path) and its eval runs."""
    tags_dir = paths.data_dir() / "tags"
    if TAGS.startswith("eval/"):  # eval/<variant>/run-<k>: one file holds both sources
        return paths.data_dir() / "tag_eval" / f"{TAGS.removeprefix('eval/')}.jsonl"
    name = f"{source}-{paths.data_version() if source == 'aic' else 'wikiart'}.jsonl"
    return tags_dir / TAGS / name


def load_tags(path) -> dict[str, dict]:
    if not path.exists():
        return {}
    tags = {}
    for line in path.open():
        if line.strip():
            row = json.loads(line)
            tags[row["artwork_id"]] = row  # a later line (a rerun) wins
    return tags


def aic_items() -> list[dict]:
    version = paths.data_version()
    tags = load_tags(tags_file("aic"))
    df = pd.read_parquet(paths.catalog_path())
    items = []
    for row in df.to_dict(orient="records"):
        a = Artwork.from_row(row)
        image = paths.processed_dir() / a.image_local_path if a.image_local_path else None
        description = a.description or ""
        items.append(
            {
                "id": a.artwork_id,
                "source": "aic",
                "title": a.title,
                "artist": a.artist,
                "date": a.date_display,
                "date_start": a.date_start,
                "medium": a.medium,
                "style": a.style,
                "place": a.place_of_origin,
                "aic_subjects": a.subjects,
                "description": description[:DESCRIPTION_CHARS] + ("…" if len(description) > DESCRIPTION_CHARS else ""),
                "source_url": a.source_url,
                # Path from the repo root; the viewer is served from there (make viewer)
                "image": f"data/processed/{version}/{a.image_local_path}" if image and image.exists() else None,
                "tags": tags.get(a.artwork_id),
            }
        )
    return items


def wikiart_items(tags: dict | None = None) -> list[dict]:
    """WikiArt rows that have tags (the main page's tags, or the ids given)."""
    csv = paths.data_dir() / "raw" / "wikiart" / "imagesinfo.csv"
    if not csv.exists():
        return []
    tags = load_tags(tags_file("wikiart")) if tags is None else tags
    if not tags:
        return []
    images = paths.data_dir() / "raw" / "wikiart" / "images"  # optional; the viewer shows images found here
    df = pd.read_csv(csv, dtype=str).fillna("")
    items = []
    for r in df.to_dict(orient="records"):
        aid = f"wikiart:{r['filename'].rsplit('.', 1)[0]}"
        if aid not in tags:
            continue
        image = f"data/raw/wikiart/images/{r['filename']}" if (images / r["filename"]).exists() else None
        date = r["date"][:-2] if r["date"].endswith(".0") else r["date"]
        items.append(
            {
                "id": aid,
                "source": "wikiart",
                "title": r["title"].strip() or "Untitled",
                "artist": r["artist"] or None,
                "date": date or None,
                "date_start": int(date[:4]) if date[:4].isdigit() else None,
                "medium": None,
                "style": r["style"] or None,
                "place": None,
                "genre": r["genre"] or None,
                "aic_subjects": [],
                "description": "",
                "source_url": None,
                "image": image,
                "tags": tags[aid],
            }
        )
    return items


# ---------------------------------------------------------------------------- versions page
def tag_versions() -> list[dict]:
    """Every set of tags on disk: [{key, label, kind, rows: {artwork_id: tags}}], oldest kind first."""
    tags_dir = paths.data_dir() / "tags"
    out = []
    for d in sorted(p for p in tags_dir.glob("tags-*") if p.is_dir()) if tags_dir.exists() else []:
        rows = {}
        for f in sorted(d.glob("*.jsonl")):
            rows.update(load_tags(f))
        if rows:
            out.append({"key": d.name, "label": f"{d.name} · full run", "kind": "full", "prompt": d.name, "rows": rows})
    eval_dir = paths.data_dir() / "tag_eval"
    for d in sorted(p for p in eval_dir.iterdir() if p.is_dir()) if eval_dir.exists() else []:
        runs = sorted(d.glob("run-*.jsonl"), key=lambda f: int(f.stem.split("-")[1]))
        for f in runs:
            rows = load_tags(f)
            if rows:  # a run where every request failed has no rows
                out.append(
                    {
                        "key": f"eval/{d.name}/{f.stem}",
                        "label": f"{d.name} · eval {f.stem.replace('-', ' ')}",
                        "kind": "eval",
                        "prompt": d.name.split("@")[0],
                        "run": int(f.stem.split("-")[1]),
                        "rows": rows,
                    }
                )
    # columns grouped by prompt version (tags-v1, tags-v2a, ...): the full run first, then its eval runs
    return sorted(out, key=lambda v: (v["prompt"], v["kind"] != "full", v["key"].split("@")[0], v.get("run", 0)))


def eval_cases() -> dict:
    path = paths.REPO_ROOT / "services" / "tag" / "eval" / "eval_set.json"
    if not path.exists():
        return {}
    return {
        c["id"]: {"why": c.get("why"), "expect": c.get("expect", {})} for c in json.loads(path.read_text())["cases"]
    }


def versions_payload(aic: list[dict]) -> dict:
    versions = tag_versions()
    cases = eval_cases()
    seen = Counter(i for v in versions for i in v["rows"])
    ids = {i for i, n in seen.items() if n >= 2} | (set(cases) & set(seen))
    by_id = {it["id"]: it for it in aic if it["id"] in ids}
    wiki_ids = {i for i in ids if i.startswith("wikiart:")}
    by_id.update({it["id"]: it for it in wikiart_items({i: True for i in wiki_ids})})
    items = []
    for i in sorted(ids, key=lambda i: (i not in cases, list(cases).index(i) if i in cases else 0, i)):
        it = by_id.get(i)
        if not it:
            continue
        items.append(
            {
                k: it.get(k)
                for k in (
                    "id",
                    "source",
                    "title",
                    "artist",
                    "date",
                    "medium",
                    "style",
                    "place",
                    "genre",
                    "image",
                    "source_url",
                )
            }
            | {"eval": cases.get(i), "tags": {v["key"]: v["rows"][i] for v in versions if i in v["rows"]}}
        )
    return {
        "dataset_version": paths.data_version(),
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "versions": [
            {k: v[k] for k in ("key", "label", "kind", "prompt")} | {"count": sum(1 for i in ids if i in v["rows"])}
            for v in versions
        ],
        "items": items,
    }


def main() -> None:
    version = paths.data_version()
    if not (tags_file("aic").exists() or tags_file("wikiart").exists()):
        raise SystemExit(f"no tags for TAGS={TAGS}: expected {tags_file('aic')} (make tag / make tag-eval first)")
    aic, wikiart = aic_items(), wikiart_items()
    out_dir = paths.data_dir() / "viewer"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{version}.json"
    payload = {
        "dataset_version": version,
        "tags_version": TAGS,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "items": aic + wikiart,
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    versions = versions_payload(aic)
    (out_dir / f"versions-{version}.json").write_text(json.dumps(versions, ensure_ascii=False, separators=(",", ":")))
    eda = paths.REPO_ROOT / "reports" / "ms3" / "eda" / f"eda-{version}.html"  # make eda; shown on the EDA page
    if not eda.exists():
        log("viewer", level="warning", message=f"no EDA report at {eda}: run make eda for the viewer's EDA page")
    (out_dir / "latest.json").write_text(
        json.dumps(
            {
                "file": f"{version}.json",
                "versions": f"versions-{version}.json",
                "eda": f"/reports/ms3/eda/eda-{version}.html" if eda.exists() else None,
            }
        )
    )
    log(
        "viewer",
        tags=TAGS,
        tag_versions=len(versions["versions"]),
        versions_paintings=len(versions["items"]),
        aic=len(aic),
        aic_tagged=sum(1 for i in aic if i["tags"]),
        wikiart=len(wikiart),
        wikiart_tagged=sum(1 for i in wikiart if i["tags"]),
        out=str(out),
        size_mb=round(out.stat().st_size / 1e6, 1),
    )


if __name__ == "__main__":
    main()
