"""Exploratory data analysis of the raw sources, as one self-contained HTML report. Owner: Alex.

Reads the data exactly as pulled, without the preprocess step's changes:
  data/raw/aic/<newest snapshot>/records.jsonl    AIC API records (ingest output)
  data/raw/wikiart/imagesinfo.csv                 WikiArt / Painter by Numbers metadata
  data/processed/<DATA_VERSION>/artworks.parquet  the catalog, only for the raw -> catalog audit
  data/processed/<DATA_VERSION>/images/, data/raw/wikiart/images/   image files, when present
Covers, for each source: columns and types, empty values, frequencies, dates, text fields and images; then
AIC vs WikiArt overlap and an audit of what preprocess keeps, drops and changes.

Writes reports/ms3/eda/eda-<DATA_VERSION>.html (open it in a browser) and eda-<DATA_VERSION>.json (the numbers).
Run from the repo root:  make eda      (teammates: make pull-data first)
"""

import json
import os
import re
import struct
import unicodedata
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
from polyhistor_schema import paths
from polyhistor_schema.logging import log
from src.main import clean_html, map_aic_record

from .render import columns, e, hbars, num, page, pct, table, tiles

OUT_DIR = paths.REPO_ROOT / "reports" / "ms3" / "eda"
TOP = 20


# ---------------------------------------------------------------------------- loading
def latest_snapshot() -> Path:
    snaps = sorted(p for p in paths.raw_dir("aic").iterdir() if p.is_dir()) if paths.raw_dir("aic").exists() else []
    if not snaps:
        raise SystemExit(f"no raw AIC snapshot in {paths.raw_dir('aic')}: run make pull-data")
    return snaps[-1]


def load_aic_raw(snapshot: Path) -> list[dict]:
    return [json.loads(line) for line in (snapshot / "records.jsonl").open() if line.strip()]


def load_wikiart() -> pd.DataFrame | None:
    csv = paths.raw_dir("wikiart") / "imagesinfo.csv"
    return pd.read_csv(csv, dtype=str, keep_default_na=False, na_values=[""]) if csv.exists() else None


# ---------------------------------------------------------------------------- generic profiling
def is_empty(v) -> bool:
    if v is None:
        return True
    if isinstance(v, float) and v != v:
        return True
    if isinstance(v, str):
        return not v.strip()
    if isinstance(v, (list, tuple, dict)):
        return len(v) == 0
    return False


def type_name(v) -> str:
    if v is None or (isinstance(v, float) and v != v):
        return "null"
    return {
        "str": "text",
        "int": "integer",
        "float": "number",
        "bool": "boolean",
        "list": "list",
        "dict": "object",
    }.get(type(v).__name__, type(v).__name__)


def short(v, n=60) -> str:
    s = ", ".join(map(str, v)) if isinstance(v, list) else str(v)
    s = re.sub(r"\s+", " ", s)
    return s if len(s) <= n else s[: n - 1] + "…"


def profile(records: list[dict], columns_: list[str]) -> list[dict]:
    """One row per column: types seen, filled share, empty-but-present share, distinct values, top values."""
    n = len(records)
    out = []
    for c in columns_:
        vals = [r.get(c) for r in records]
        filled = [v for v in vals if not is_empty(v)]
        present_empty = sum(1 for v in vals if v is not None and not (isinstance(v, float) and v != v) and is_empty(v))
        keys = [
            json.dumps(v, ensure_ascii=False, sort_keys=True) if isinstance(v, (list, dict)) else str(v) for v in filled
        ]
        top = Counter(keys).most_common(3)
        out.append(
            {
                "column": c,
                "types": "/".join(sorted({type_name(v) for v in vals})),
                "filled": len(filled),
                "filled_share": len(filled) / n if n else 0,
                "empty_but_present": present_empty,
                "distinct": len(set(keys)),
                "top": [(short(json.loads(k) if k[:1] in "[{" else k, 40), m) for k, m in top],
            }
        )
    return out


def profile_table(prof: list[dict]) -> str:
    rows = [
        [
            p["column"],
            p["types"],
            num(p["filled"]),
            pct(p["filled_share"]),
            num(p["empty_but_present"]),
            num(p["distinct"]),
            "; ".join(f"{v} ({m})" for v, m in p["top"]),
        ]
        for p in prof
    ]
    return table(
        ["column", "types", "filled", "filled %", "empty but present", "distinct values", "most frequent (count)"],
        rows,
        {2, 3, 4, 5},
    )


def counts(values, n=TOP) -> list[tuple[str, int]]:
    c = Counter(v for v in values if not is_empty(v))
    return c.most_common(n)


def quantiles(xs: list[float]) -> dict:
    s = pd.Series([x for x in xs if x is not None], dtype=float)
    if s.empty:
        return {}
    q = s.quantile([0, 0.25, 0.5, 0.75, 1]).tolist()
    return {
        "n": int(s.size),
        "min": q[0],
        "p25": q[1],
        "median": q[2],
        "p75": q[3],
        "max": q[4],
        "mean": float(s.mean()),
    }


def qrow(name: str, q: dict, unit="") -> list:
    return [name] + ([num(q.get(k)) + unit for k in ("n", "min", "p25", "median", "p75", "max")] if q else ["–"] * 6)


def bin_counts(xs: list[float], edges: list[float], labels: list[str]) -> list[tuple[str, int]]:
    out = [0] * len(labels)
    for x in xs:
        if x is None:
            continue
        for i in range(len(labels)):
            if edges[i] <= x < edges[i + 1]:
                out[i] += 1
                break
    return list(zip(labels, out, strict=False))


def norm_text(s) -> str:
    if is_empty(s):
        return ""
    s = unicodedata.normalize("NFKD", str(s))
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def century_label(year: int) -> str:
    if year < 0:
        return "BCE"
    c = year // 100 + 1
    return f"{c}{'th' if 10 <= c % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(c % 10, 'th')} c."


CENTURY_EDGES = [-10000, 0] + list(range(1100, 2101, 100))
CENTURY_LABELS = ["BCE", "1st–11th c."] + [century_label(y) for y in range(1100, 2100, 100)]


def jpeg_size(path: Path) -> tuple[int, int] | None:
    """Width and height from a JPEG's SOF header, without an imaging library."""
    try:
        with path.open("rb") as f:
            if f.read(2) != b"\xff\xd8":
                return None
            while True:
                marker = f.read(2)
                if len(marker) < 2 or marker[0] != 0xFF:
                    return None
                if marker[1] in (0xD8, 0x01) or 0xD0 <= marker[1] <= 0xD7:
                    continue
                size = struct.unpack(">H", f.read(2))[0]
                if marker[1] in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    h, w = struct.unpack(">xHH", f.read(5))
                    return w, h
                f.seek(size - 2, 1)
    except (OSError, struct.error):
        return None


ASPECT_EDGES = [0, 0.5, 0.67, 0.8, 0.95, 1.05, 1.25, 1.5, 2.0, 3.0, 100]
ASPECT_LABELS = ["<0.5", "0.5–0.67", "0.67–0.8", "0.8–0.95", "≈1", "1.05–1.25", "1.25–1.5", "1.5–2", "2–3", ">3"]


# ---------------------------------------------------------------------------- AIC
def aic_section(raw: list[dict], snapshot: Path) -> tuple[str, dict]:
    n = len(raw)
    cols = list(dict.fromkeys(k for r in raw for k in r))
    prof = profile(raw, cols)
    stats = {"records": n, "columns": len(cols), "snapshot": snapshot.name, "profile": prof}

    by_filled = sorted(((p["column"], p["filled_share"]) for p in prof), key=lambda t: -t[1])
    starts = [r.get("date_start") for r in raw if isinstance(r.get("date_start"), (int, float))]
    span = [
        r["date_end"] - r["date_start"]
        for r in raw
        if isinstance(r.get("date_start"), int) and isinstance(r.get("date_end"), int)
    ]
    stats["date_start"] = quantiles(starts)
    stats["date_span_years"] = quantiles(span)
    stats["before_1000"] = [
        {"id": r["id"], "title": r["title"], "date": r.get("date_display")}
        for r in raw
        if isinstance(r.get("date_start"), int) and r["date_start"] < 1000
    ]

    medium_head = [str(r.get("medium_display") or "").split(";")[0].split(",")[0].strip() for r in raw]
    subj = [t for r in raw for t in (r.get("subject_titles") or [])]
    themes = [t for r in raw for t in (r.get("theme_titles") or [])]
    subj_per = [len(r.get("subject_titles") or []) for r in raw]
    image_ids = Counter(r.get("image_id") for r in raw if r.get("image_id"))
    shared_images = {k: v for k, v in image_ids.items() if v > 1}
    titles = Counter(r.get("title") for r in raw)
    subj_set = set(subj)
    plural_pairs = sorted(t for t in subj_set if t + "s" in subj_set)
    stats.update(
        {
            "subject_plural_pairs": plural_pairs,
            "subject_titles_distinct": len(set(subj)),
            "theme_titles_distinct": len(set(themes)),
            "shared_image_ids": len(shared_images),
            "duplicate_titles": sum(v for v in titles.values() if v > 1),
            "public_domain_false": sum(1 for r in raw if r.get("is_public_domain") is False),
        }
    )

    html = [
        f'<section id="aic"><h2>AIC: raw API records</h2><p class="lede">{num(n)} records from <code>data/raw/aic/{e(snapshot.name)}/records.jsonl</code>, '
        f"exactly as the ingest step saved them ({len(cols)} fields requested from <code>/artworks/search</code>).</p>",
        '<div class="card">',
        profile_table(prof),
        "</div>",
        '<div class="grid2" style="margin-top:16px">',
        '<div class="card">',
        hbars(
            [(c, s) for c, s in by_filled],
            "Filled values per field",
            "share of the records with a non-empty value",
            fmt=pct,
        ),
        "</div>",
        '<div class="card">',
        columns(
            bin_counts(starts, CENTURY_EDGES, CENTURY_LABELS),
            "date_start by century",
            f"{num(len(starts))} records with a start year; {num(n - len(starts))} without",
            every=1,
        ),
        "</div>",
        '<div class="card">',
        hbars(
            counts(r.get("place_of_origin") for r in raw),
            "place_of_origin, top 20",
            f"{len({r.get('place_of_origin') for r in raw})} distinct values: countries, regions and cities mixed",
            total=n,
        ),
        "</div>",
        '<div class="card">',
        hbars(
            counts(r.get("style_title") for r in raw),
            "style_title, top 20",
            "periods, cultures and movements share one field",
            total=n,
        ),
        "</div>",
        '<div class="card">',
        hbars(
            counts(r.get("artist_title") for r in raw),
            "artist_title, top 20",
            f"{num(sum(1 for r in raw if is_empty(r.get('artist_title'))))} records have no artist",
            total=n,
        ),
        "</div>",
        '<div class="card">',
        hbars(counts(medium_head), "medium_display (first phrase), top 20", "", total=n),
        "</div>",
        '<div class="card">',
        hbars(
            counts(subj),
            "subject_titles, top 20",
            f"{num(len(set(subj)))} distinct subjects; median {num(int(pd.Series(subj_per).median()))} per record; "
            f"{len(plural_pairs)} appear both singular and plural (woman/women)",
        ),
        "</div>",
        '<div class="card">',
        hbars(
            counts(themes),
            "theme_titles (all)",
            f"{num(len(set(themes)))} distinct: museum collections and tours, not depicted themes",
        ),
        "</div>",
        "</div>",
        "<h3>Dates</h3>",
        table(
            ["", "n", "min", "p25", "median", "p75", "max"],
            [qrow("date_start", stats["date_start"]), qrow("date_end − date_start (years)", stats["date_span_years"])],
            {1, 2, 3, 4, 5, 6},
        ),
    ]
    if stats["before_1000"]:
        html.append(
            "<p class='muted'>Before 1000 CE: "
            + "; ".join(f"aic:{b['id']} {e(b['title'])} ({e(b['date'])})" for b in stats["before_1000"])
            + ".</p>"
        )
    if shared_images:
        ids = [f"aic:{r['id']}" for r in raw if r.get("image_id") in shared_images]
        html.append(
            f"<p class='muted'>{len(shared_images)} image_id values are shared by more than one record: {e(', '.join(ids))}.</p>"
        )
    html.append("</section>")
    return "".join(html), stats


def aic_text_section(raw: list[dict]) -> tuple[str, dict]:
    n = len(raw)
    desc_raw = [r.get("description") for r in raw]
    desc = [clean_html(d) for d in desc_raw]
    words = [len(d.split()) for d in desc if d]
    html_tags = sum(1 for d in desc_raw if d and re.search(r"<[^>]+>", d))
    insc = [r.get("inscriptions") for r in raw if not is_empty(r.get("inscriptions"))]
    exh = [r.get("exhibition_history") for r in raw if not is_empty(r.get("exhibition_history"))]
    title_words = [len(str(r.get("title") or "").split()) for r in raw]
    cjk = sum(1 for r in raw if re.search(r"[぀-ヿ㐀-鿿]", str(r.get("title") or "")))
    non_ascii = sum(1 for r in raw if re.search(r"[^\x00-\x7f]", str(r.get("title") or "")))
    no_desc = [r for r in raw if is_empty(r.get("description"))]
    no_text = [r for r in no_desc if is_empty(r.get("subject_titles"))]
    stats = {
        "with_description": len(words),
        "description_words": quantiles(words),
        "descriptions_with_html": html_tags,
        "with_inscriptions": len(insc),
        "with_exhibition_history": len(exh),
        "title_words": quantiles(title_words),
        "titles_with_cjk": cjk,
        "titles_non_ascii": non_ascii,
        "no_description": len(no_desc),
        "no_description_no_subjects": len(no_text),
    }
    word_edges = [0, 25, 50, 75, 100, 150, 200, 300, 400, 10**6]
    word_labels = ["<25", "25–49", "50–74", "75–99", "100–149", "150–199", "200–299", "300–399", "400+"]
    html = [
        '<section id="aic-text"><h2>AIC: text fields</h2><p class="lede">Text is what the RAG index and the tags are built from, '
        "so these counts decide how many paintings need generated text.</p>",
        tiles(
            [
                ("with a description", f"{num(len(words))} ({pct(len(words) / n)})"),
                ("no description", num(len(no_desc))),
                ("no description and no subjects", num(len(no_text))),
                ("descriptions containing HTML", num(html_tags)),
                ("with inscriptions", num(len(insc))),
                ("with exhibition history", num(len(exh))),
            ]
        ),
        '<div class="grid2" style="margin-top:16px"><div class="card">',
        columns(
            bin_counts(words, word_edges, word_labels),
            "Description length (words, after stripping HTML)",
            f"median {num(stats['description_words'].get('median'))} words",
        ),
        '</div><div class="card">',
        table(
            ["", "n", "min", "p25", "median", "p75", "max"],
            [qrow("description words", stats["description_words"]), qrow("title words", stats["title_words"])],
            {1, 2, 3, 4, 5, 6},
        ),
        f"<p class='muted'>{num(non_ascii)} titles contain non-ASCII characters, {num(cjk)} contain Chinese or Japanese script "
        "(AIC often gives the original title after the English one). Descriptions are CC-BY 4.0; the rest of the record is CC0.</p>",
        "</div></div></section>",
    ]
    return "".join(html), stats


def aic_images_section(raw: list[dict]) -> tuple[str, dict]:
    img_dir = paths.images_dir()
    with_id = [r for r in raw if r.get("image_id")]
    files = {p.stem: p for p in img_dir.glob("*.jpg")} if img_dir.exists() else {}
    on_disk = [r for r in with_id if str(r["id"]) in files]
    missing = [f"aic:{r['id']}" for r in with_id if str(r["id"]) not in files]
    sizes = [jpeg_size(files[str(r["id"])]) for r in on_disk]
    sizes = [s for s in sizes if s]
    widths, heights = [w for w, _ in sizes], [h for _, h in sizes]
    aspects = [w / h for w, h in sizes if h]
    kb = [files[str(r["id"])].stat().st_size / 1024 for r in on_disk]
    stats = {
        "with_image_id": len(with_id),
        "on_disk": len(on_disk),
        "missing": missing,
        "extreme_aspect": sum(1 for a in aspects if a < 0.5 or a > 2),
        "width": quantiles(widths),
        "height": quantiles(heights),
        "aspect": quantiles(aspects),
        "kb": quantiles(kb),
        "images_dir": str(img_dir),
    }
    if not files:
        return (
            '<section id="aic-images"><h2>AIC: images</h2><p class="lede">No images found in '
            f"<code>{e(img_dir)}</code>; run <code>make pull-data</code> to include them.</p></section>"
        ), stats
    html = [
        '<section id="aic-images"><h2>AIC: images</h2><p class="lede">IIIF downloads at 400 px wide (<code>/full/400,/0/default.jpg</code>), '
        "read from the files on disk.</p>",
        tiles(
            [
                ("records with image_id", num(len(with_id))),
                ("images on disk", num(len(on_disk))),
                ("no image file", num(len(missing))),
                ("median size", f"{num(stats['kb'].get('median'))} KB"),
            ]
        ),
        '<div class="grid2" style="margin-top:16px"><div class="card">',
        columns(
            bin_counts(aspects, ASPECT_EDGES, ASPECT_LABELS),
            "Aspect ratio (width ÷ height)",
            "<1 portrait, ≈1 square, >1 landscape; scrolls and screens sit at the extremes",
        ),
        '</div><div class="card">',
        table(
            ["", "n", "min", "p25", "median", "p75", "max"],
            [
                qrow("width (px)", stats["width"]),
                qrow("height (px)", stats["height"]),
                qrow("file size (KB)", stats["kb"]),
            ],
            {1, 2, 3, 4, 5, 6},
        ),
        f"<details><summary>{len(missing)} records without an image file</summary><p class='muted'>{e(', '.join(missing))}</p></details>",
        "</div></div></section>",
    ]
    return "".join(html), stats


# ---------------------------------------------------------------------------- WikiArt
DATE_FORMATS = [
    ("year", r"^\d{3,4}$"),
    ("year as float (1955.0)", r"^\d{3,4}\.0$"),
    ("circa (c.1902)", r"^c\.\s?\d{3,4}$"),
    ("other text", r"."),
]


def wikiart_year(d) -> int | None:
    if is_empty(d):
        return None
    m = re.search(r"(\d{3,4})", str(d))
    return int(m.group(1)) if m else None


def wikiart_section(w: pd.DataFrame) -> tuple[str, dict]:
    n = len(w)
    recs = w.to_dict(orient="records")
    prof = profile(recs, list(w.columns))
    fmt_counts = Counter()
    for d in w["date"]:
        if is_empty(d):
            fmt_counts["missing"] += 1
            continue
        fmt_counts[next(name for name, rx in DATE_FORMATS if re.search(rx, str(d).strip()))] += 1
    years = [wikiart_year(d) for d in w["date"]]
    years_ok = [y for y in years if y]
    px = pd.to_numeric(w["pixelsx"], errors="coerce")
    py = pd.to_numeric(w["pixelsy"], errors="coerce")
    mb = pd.to_numeric(w["size_bytes"], errors="coerce") / 1e6
    mp = (px * py / 1e6).dropna().tolist()
    aspects = (px / py).replace([float("inf")], pd.NA).dropna().tolist()
    untitled = sum(1 for t in w["title"] if is_empty(t) or norm_text(t) in ("untitled", "untitled 1", "no title"))
    dup = (
        w.duplicated(["artist", "title"], keep=False)
        & w["title"].notna()
        & ~w["title"].fillna("").str.lower().str.startswith("untitled")
    )
    img_dir = Path(os.environ.get("WIKIART_IMAGES_DIR") or paths.raw_dir("wikiart") / "images")
    on_disk = sum(1 for _ in img_dir.glob("*.jpg")) if img_dir.exists() else 0
    stats = {
        "rows": n,
        "columns": list(w.columns),
        "profile": prof,
        "date_formats": dict(fmt_counts),
        "year": quantiles(years_ok),
        "megapixels": quantiles(mp),
        "aspect": quantiles(aspects),
        "size_mb": quantiles(mb.dropna().tolist()),
        "untitled_or_missing_title": untitled,
        "same_artist_and_title_rows": int(dup.sum()),
        "images_on_disk": on_disk,
        "artists_at_cap": int((w["artist"].value_counts() >= 495).sum()),
        "max_per_artist": int(w["artist"].value_counts().max()),
        "artists": int(w["artist"].nunique()),
        "styles": int(w["style"].nunique()),
        "genres": int(w["genre"].nunique()),
    }
    year_edges = [0] + list(range(1400, 2001, 50)) + [2100]  # equal 50-year bins
    year_labels = ["<1400"] + [f"{y}–{str(y + 49)[2:]}" for y in range(1400, 2000, 50)] + ["2000+"]
    html = [
        f'<section id="wikiart"><h2>WikiArt: imagesinfo.csv</h2><p class="lede">{num(n)} rows from <code>data/raw/wikiart/imagesinfo.csv</code> '
        "(Painter by Numbers metadata), read as text so nothing is converted on the way in.</p>",
        tiles(
            [
                ("rows", num(n)),
                ("artists", num(stats["artists"])),
                ("styles", num(stats["styles"])),
                ("genres", num(stats["genres"])),
                ("untitled or no title", num(untitled)),
                ("images on disk", num(on_disk)),
            ]
        ),
        '<div class="card" style="margin-top:16px">',
        profile_table(prof),
        "</div>",
        '<div class="grid2" style="margin-top:16px">',
        '<div class="card">',
        hbars(counts(w["style"]), "style, top 20", f"{stats['styles']} distinct styles", total=n),
        "</div>",
        '<div class="card">',
        hbars(counts(w["genre"]), "genre, top 20", f"{stats['genres']} distinct genres", total=n),
        "</div>",
        '<div class="card">',
        hbars(counts(w["artist"]), "artist, top 20", f"{num(stats['artists'])} distinct artists", total=n),
        "</div>",
        '<div class="card">',
        hbars(
            sorted(fmt_counts.items(), key=lambda t: -t[1]),
            "How the date column is written",
            f"a year can be read from {num(len(years_ok))} rows ({pct(len(years_ok) / n)})",
            total=n,
        ),
        "</div>",
        '<div class="card">',
        columns(bin_counts(years_ok, year_edges, year_labels), "Year (first 3–4 digit number in date)", "", every=1),
        "</div>",
        '<div class="card">',
        columns(bin_counts(aspects, ASPECT_EDGES, ASPECT_LABELS), "Aspect ratio (pixelsx ÷ pixelsy)", ""),
        "</div>",
        "</div>",
        "<h3>Image dimensions (from the CSV)</h3>",
        table(
            ["", "n", "min", "p25", "median", "p75", "max"],
            [
                qrow("megapixels", stats["megapixels"]),
                qrow("file size (MB)", stats["size_mb"]),
                qrow("year", stats["year"]),
            ],
            {1, 2, 3, 4, 5, 6},
        ),
        f"<p class='muted'>{num(int(dup.sum()))} rows share their artist and (non-'Untitled') title with another row: series, versions or duplicates. "
        "The source column says where the record came from (wikiart or wikipedia).</p>",
        "</section>",
    ]
    return "".join(html), stats


# ---------------------------------------------------------------------------- overlap
def overlap_section(raw: list[dict], w: pd.DataFrame) -> tuple[str, dict]:
    aic_art = Counter(norm_text(r.get("artist_title")) for r in raw if not is_empty(r.get("artist_title")))
    wiki_art = Counter(norm_text(a) for a in w["artist"] if not is_empty(a))
    shared = sorted(set(aic_art) & set(wiki_art), key=lambda a: -(aic_art[a] + wiki_art[a]))
    aic_styles = {norm_text(r.get("style_title")) for r in raw if not is_empty(r.get("style_title"))}
    wiki_styles = {norm_text(s) for s in w["style"] if not is_empty(s)}
    shared_styles = sorted(aic_styles & wiki_styles)
    # same artist and same title in both sources: likely the same painting
    wiki_keys = {}
    for r in w.to_dict(orient="records"):
        t = norm_text(r.get("title"))
        if t and not t.startswith("untitled"):
            wiki_keys.setdefault((norm_text(r.get("artist")), t), []).append(r)
    dupes, series = [], []  # same artist + title: within 2 years (or no WikiArt year) = likely the same work
    for r in raw:
        key = (norm_text(r.get("artist_title")), norm_text(r.get("title")))
        if key[0] and key in wiki_keys:
            for m in wiki_keys[key]:
                y = wikiart_year(m.get("date"))
                row = (
                    f"aic:{r['id']}",
                    r.get("title"),
                    r.get("artist_title"),
                    r.get("date_display"),
                    f"wikiart:{str(m['filename']).rsplit('.', 1)[0]}",
                    m.get("date") if not is_empty(m.get("date")) else "–",
                )
                start = r.get("date_start") if isinstance(r.get("date_start"), int) else None
                end = r.get("date_end") if isinstance(r.get("date_end"), int) else start
                (dupes if y is None or start is None or start - 2 <= y <= (end or start) + 2 else series).append(row)
    per_aic = Counter(
        d[0] for d in dupes
    )  # a title matching 3+ WikiArt works is a series (Water Lilies), not one painting
    series += [d for d in dupes if per_aic[d[0]] > 2]
    dupes = [d for d in dupes if per_aic[d[0]] <= 2]
    aic_c = bin_counts(
        [r["date_start"] for r in raw if isinstance(r.get("date_start"), int)], CENTURY_EDGES, CENTURY_LABELS
    )
    wiki_c = bin_counts([y for y in (wikiart_year(d) for d in w["date"]) if y], CENTURY_EDGES, CENTURY_LABELS)
    keep = [i for i, ((_, a), (_, b)) in enumerate(zip(aic_c, wiki_c, strict=False)) if a or b]
    ta, tb = sum(a for _, a in aic_c) or 1, sum(b for _, b in wiki_c) or 1
    stats = {
        "shared_artists": len(shared),
        "aic_artists": len(aic_art),
        "wikiart_artists": len(wiki_art),
        "shared_styles": shared_styles,
        "likely_same_painting": len({d[0] for d in dupes}),
        "likely_same_pairs": len(dupes),
        "same_title_other_year": len(series),
    }
    html = [
        '<section id="overlap"><h2>AIC vs WikiArt</h2><p class="lede">Names compared after lowercasing and removing accents and punctuation, '
        'so "Jean-Baptiste-Camille Corot" and "Jean-Baptiste Camille Corot" match but "Hiroshige" and "Utagawa Hiroshige" do not: '
        "the counts below are a lower bound.</p>",
        tiles(
            [
                ("artists in both", f"{num(len(shared))} of {num(len(aic_art))} AIC"),
                ("style names in both", num(len(shared_styles))),
                ("AIC paintings likely in WikiArt", num(stats["likely_same_painting"])),
                ("same artist + title: series or other year", num(len(series))),
            ]
        ),
        '<div class="grid2" style="margin-top:16px"><div class="card">',
        columns(
            [(aic_c[i][0], aic_c[i][1] / ta) for i in keep],
            "Share of each source by century",
            "AIC from date_start, WikiArt from the year in date",
            series2=[wiki_c[i][1] / tb for i in keep],
            fmt=lambda x: pct(x),
            every=1,
        ),
        '</div><div class="card">',
        table(
            ["artist (both sources)", "AIC", "WikiArt"],
            [[a, num(aic_art[a]), num(wiki_art[a])] for a in shared[:15]],
            {1, 2},
        ),
        "</div></div>",
        f"<p class='muted'>Style names in both: {e(', '.join(shared_styles) or 'none')}.</p>",
        "<h3>Likely the same painting in both sources</h3>",
        "<p class='muted'>Same artist and title (not 'Untitled'), and the WikiArt year falls within the AIC date range ±2 years or is missing. "
        "A title that matches 3+ WikiArt works, or whose years disagree, is counted as a probable series instead (Monet's Water Lilies, Vétheuil).</p>",
        (
            table(["AIC", "title", "artist", "AIC date", "WikiArt", "WikiArt date"], dupes[:40])
            if dupes
            else "<p class='muted'>None found by exact artist + title.</p>"
        ),
        (
            f"<details><summary>{len(dupes) - 40} more pairs</summary>"
            + table(["AIC", "title", "artist", "AIC date", "WikiArt", "WikiArt date"], dupes[40:])
            + "</details>"
        )
        if len(dupes) > 40
        else "",
        "</section>",
    ]
    return "".join(html), stats


# ---------------------------------------------------------------------------- raw -> catalog audit
AUDIT = [  # (raw field, catalog field, what preprocess does)
    ("id", "artwork_id", "prefixed: aic:<id>"),
    ("title", "title", 'kept; empty becomes "Untitled"'),
    ("artist_title", "artist", "kept"),
    ("date_display", "date_display", "kept"),
    ("date_start", "date_start", "kept"),
    ("date_end", "date_end", "kept"),
    ("medium_display", "medium", "kept"),
    ("place_of_origin", "place_of_origin", "kept, not normalized (countries and cities mixed)"),
    ("style_title", "style", "kept"),
    ("subject_titles", "subjects", "merged with theme_titles, de-duplicated, sorted"),
    ("theme_titles", "subjects", "merged into subjects"),
    ("description", "description", "HTML tags removed, entities unescaped, whitespace collapsed"),
    ("image_id", "image_url, image_local_path", "IIIF URL at 400 px; local path images/<id>.jpg"),
    ("—", "source_url", "built: artic.edu/artworks/<id>"),
    ("—", "description_license, rights_status, dataset_version", "set by the schema"),
    ("inscriptions", "—", "dropped"),
    ("exhibition_history", "—", "dropped"),
    ("is_public_domain", "—", "dropped (the ingest query already requires it)"),
    ("_score", "—", "dropped (search relevance, always null)"),
]


def audit_section(raw: list[dict], snapshot: Path) -> tuple[str, dict]:
    cat_path = paths.catalog_path()
    if not cat_path.exists():
        return (
            f'<section id="audit"><h2>Raw → catalog audit</h2><p class="lede">No catalog at <code>{e(cat_path)}</code>.</p></section>',
            {},
        )
    cat = pd.read_parquet(cat_path)
    cat_rows = {r["artwork_id"]: r for r in cat.to_dict(orient="records")}
    version = paths.data_version()
    raw_ids = {f"aic:{r['id']}" for r in raw}
    # rebuild the catalog from raw with the same code, then compare field by field
    rebuilt = {a.artwork_id: a.model_dump() for a in (map_aic_record(r, version) for r in raw)}
    fields = [c for c in cat.columns if c in next(iter(rebuilt.values()))]
    mismatch = Counter()
    for i, r in rebuilt.items():
        c = cat_rows.get(i)
        if c is None:
            continue
        for f in fields:
            a, b = r.get(f), c.get(f)
            b = list(b) if hasattr(b, "tolist") and not isinstance(b, str) else b
            if (
                not (is_empty(a) and is_empty(b))
                and a != b
                and not (isinstance(a, float) and isinstance(b, float) and a == b)
            ):
                mismatch[f] += 1
    theme_set = {t for r in raw for t in (r.get("theme_titles") or [])}
    rows_with_theme_subjects = sum(1 for r in raw if set(r.get("theme_titles") or []))
    fair = {"Century of Progress", "world's fairs", "Chicago World's Fairs"}
    rows_with_fair = sum(1 for r in raw if fair & set(r.get("subject_titles") or []))
    stats = {
        "raw_records": len(raw),
        "catalog_rows": len(cat),
        "only_in_raw": sorted(raw_ids - set(cat_rows)),
        "only_in_catalog": sorted(set(cat_rows) - raw_ids),
        "fields_compared": fields,
        "field_mismatches": dict(mismatch),
        "records_with_theme_titles": rows_with_theme_subjects,
        "records_with_worlds_fair_subjects": rows_with_fair,
        "theme_titles": sorted(theme_set),
    }
    filled_raw = {p: sum(1 for r in raw if not is_empty(r.get(p))) for p, _, _ in AUDIT if p != "—"}
    first_cat = {c: c.split(",")[0].strip() for _, c, _ in AUDIT}
    filled_cat = {
        c: int(
            sum(
                1
                for v in cat[first_cat[c]]
                if not is_empty(list(v) if hasattr(v, "tolist") and not isinstance(v, str) else v)
            )
        )
        for _, c, _ in AUDIT
        if first_cat[c] in cat.columns
    }
    rows = [
        [p, c, num(filled_raw.get(p)) if p != "—" else "–", num(filled_cat.get(c)) if c in filled_cat else "–", what]
        for p, c, what in AUDIT
    ]
    same = "every field matches" if not mismatch else ", ".join(f"{f}: {m} rows differ" for f, m in mismatch.items())
    html = [
        '<section id="audit"><h2>Raw → catalog audit</h2><p class="lede">What <code>services/preprocess</code> keeps, changes and drops. '
        f"The catalog <code>{e(cat_path.relative_to(paths.REPO_ROOT) if cat_path.is_relative_to(paths.REPO_ROOT) else cat_path)}</code> was rebuilt here from the raw records with the same "
        f"<code>map_aic_record</code> and compared row by row: {e(same)}.</p>",
        tiles(
            [
                ("raw records", num(len(raw))),
                ("catalog rows", num(len(cat))),
                ("only in raw", num(len(stats["only_in_raw"]))),
                ("only in catalog", num(len(stats["only_in_catalog"]))),
            ]
        ),
        '<div class="card" style="margin-top:16px">',
        table(["raw field", "catalog field", "filled (raw)", "filled (catalog)", "preprocess"], rows, {2, 3}),
        "</div>",
        f"<p>Two things the audit turns up in <code>subjects</code>: {num(rows_with_theme_subjects)} records get museum theme labels "
        f"merged in ({e(', '.join(sorted(theme_set)[:8]))}{'…' if len(theme_set) > 8 else ''}), and {num(rows_with_fair)} carry the subjects "
        '"Century of Progress" / "world\'s fairs" / "Chicago World\'s Fairs", which record that the painting was shown at the 1933–34 fair, not what it depicts.</p>',
        "</section>",
    ]
    return "".join(html), stats


# ---------------------------------------------------------------------------- findings
def findings(s: dict) -> list[str]:
    a, t, i, w, o, au = (
        s["aic"],
        s["aic_text"],
        s["aic_images"],
        s.get("wikiart") or {},
        s.get("overlap") or {},
        s.get("audit") or {},
    )
    out = [
        f"AIC: {num(t['no_description'])} of {num(a['records'])} paintings ({pct(t['no_description'] / a['records'])}) have no description, and "
        f"{num(t['no_description_no_subjects'])} have neither a description nor subjects: these need generated text (LLM tags) before they can be retrieved by text.",
        f"AIC style_title mixes centuries, cultures and movements in one field ({next((p['distinct'] for p in a['profile'] if p['column'] == 'style_title'), '?')} values, "
        f"{pct(1 - next((p['filled_share'] for p in a['profile'] if p['column'] == 'style_title'), 0))} empty), and place_of_origin mixes countries and cities: "
        "neither works as a facet without normalizing (tags-v2 period and place do this).",
        f'AIC theme_titles are museum collections ("Essentials", "Save Ferris"), and the world\'s-fair subjects tag {num(au.get("records_with_worlds_fair_subjects", 0))} paintings by exhibition, '
        "not content; preprocess merges both into subjects. Consider dropping them from subjects.",
        f"AIC subjects are not a controlled list: {len(a.get('subject_plural_pairs', []))} appear in both singular and plural form "
        f"({', '.join(a.get('subject_plural_pairs', [])[:4])}...), so normalize them before using them as facets or tags.",
        f"AIC keeps text the catalog drops: inscriptions on {num(t['with_inscriptions'])} records and exhibition history on {num(t['with_exhibition_history'])}. "
        "Inscriptions are short, factual and useful for RAG.",
        f"AIC images: {num(i.get('on_disk', 0))} of {num(i.get('with_image_id', 0))} on disk; {len(i.get('missing', []))} have no file (AIC answered 403 when they were downloaded), "
        "so those paintings can only be tagged and retrieved from metadata.",
        f"{num(i.get('extreme_aspect', 0))} AIC images are very tall or very wide (aspect ratio below 0.5 or above 2: hanging scrolls, handscrolls, screens). "
        "A square center crop, as CLIP preprocessing does by default, keeps less than half of each: pad or tile these for the image index.",
    ]
    if a.get("before_1000"):
        out.append(
            f"{len(a['before_1000'])} AIC 'paintings' date before 1000 CE (an Egyptian papyrus, an ostracon, a painted textile, a Qur'an page...): the API's type filter lets non-paintings through, "
            "as with the calligraphy leaves found in tagging."
        )
    if w:
        miss_date = w["date_formats"].get("missing", 0)
        out.append(
            f"WikiArt: {num(miss_date)} of {num(w['rows'])} rows ({pct(miss_date / w['rows'])}) have no date, and dates come in several formats "
            '("1955", "1955.0", "c.1902"): parse the year before using it.'
        )
        out.append(
            f"WikiArt is capped per artist: the largest artist has {num(w['max_per_artist'])} works and {num(w['artists_at_cap'])} artists have 495 or more, "
            "so artist counts reflect the dataset's sampling, not each artist's output."
        )
        out.append(
            f"WikiArt titles: {num(w['untitled_or_missing_title'])} are missing or 'Untitled', so metadata-only tags cannot tell those works apart; "
            f"{num(w['same_artist_and_title_rows'])} rows share artist and title with another row."
        )
        out.append(
            f"WikiArt image sizes vary widely (median {w['megapixels'].get('median', 0):.1f} MP, max {w['megapixels'].get('max', 0):.0f} MP): "
            "resize to one size before embedding or sending to an LLM."
        )
    if o:
        out.append(
            f"Overlap: {num(o['shared_artists'])} artists appear in both sources, and {num(o['likely_same_painting'])} AIC paintings are probably also in WikiArt "
            "(same artist and title, matching year): deduplicate before both sources go into one index."
        )
    if au:
        mism = au.get("field_mismatches") or {}
        out.append(
            "The catalog is exactly reproducible from the raw snapshot."
            if not mism and not au.get("only_in_raw") and not au.get("only_in_catalog")
            else f"The catalog differs from a rebuild of the raw snapshot: {mism}."
        )
    return out


def main() -> None:
    snapshot = latest_snapshot()
    raw = load_aic_raw(snapshot)
    w = load_wikiart()
    version = paths.data_version()
    stats, body = {}, []
    sections = [
        ("aic", "AIC records", lambda: aic_section(raw, snapshot)),
        ("aic_text", "AIC text", lambda: aic_text_section(raw)),
        ("aic_images", "AIC images", lambda: aic_images_section(raw)),
    ]
    if w is not None:
        sections += [
            ("wikiart", "WikiArt", lambda: wikiart_section(w)),
            ("overlap", "AIC vs WikiArt", lambda: overlap_section(raw, w)),
        ]
    sections.append(("audit", "Raw → catalog", lambda: audit_section(raw, snapshot)))
    for key, _, fn in sections:
        html, st = fn()
        stats[key] = st
        body.append(html)
    found = findings(stats)
    stats["findings"] = found
    anchors = {
        "aic": "aic",
        "aic_text": "aic-text",
        "aic_images": "aic-images",
        "wikiart": "wikiart",
        "overlap": "overlap",
        "audit": "audit",
    }
    intro = (
        '<section id="findings"><h2>Findings</h2><ul class="findings">'
        + "".join(f"<li>{e(f)}</li>" for f in found)
        + "</ul></section>"
    )
    generated = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    sub = (
        f"{e(version)} · raw AIC snapshot {e(snapshot.name)} · generated {generated} by <code>make eda</code> "
        f"(services/preprocess/eda) · git {e(os.environ.get('GIT_COMMIT', 'unknown'))}"
    )
    doc = page(
        f"PolyHistor data EDA · {version}",
        sub,
        [("findings", "Findings")] + [(anchors[k], t) for k, t, _ in sections],
        intro + "".join(body),
    )
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"eda-{version}.html"
    out.write_text(doc)
    (OUT_DIR / f"eda-{version}.json").write_text(
        json.dumps(
            {"generated": generated, "dataset_version": version, **stats}, indent=1, default=str, ensure_ascii=False
        )
    )
    log(
        "eda",
        out=str(out),
        aic=len(raw),
        wikiart=0 if w is None else len(w),
        findings=len(found),
        size_kb=round(out.stat().st_size / 1024),
    )


if __name__ == "__main__":
    main()
