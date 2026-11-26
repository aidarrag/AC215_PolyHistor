"""Stratified random sample of WikiArt rows, so a partial tagging run looks like the whole collection. Owner: Alex.

Strata are every combination of the characteristics the CSV has: style x genre x era (the year parsed from
`date`, or "no date"). Each stratum gets a share of the sample proportional to its size (largest-remainder
rounding, so the total is exact), and rows are drawn at random within it. Seeded and computed from the CSV
alone, so the same --sample/--seed always selects the same rows: a batch rerun sees the same selection.

The selection and how well it matches the population (per-characteristic shares) are saved to
data/tags/samples/wikiart-n<N>-seed<seed>.json.
"""

import json
import random
import re
from collections import Counter

import pandas as pd
from polyhistor_schema import paths
from polyhistor_schema.logging import log

ERA_EDGES = [
    (0, 1400, "before 1400"),
    (1400, 1500, "1400s"),
    (1500, 1600, "1500s"),
    (1600, 1700, "1600s"),
    (1700, 1800, "1700s"),
    (1800, 1850, "1800–49"),
    (1850, 1900, "1850–99"),
    (1900, 1950, "1900–49"),
    (1950, 2000, "1950–99"),
    (2000, 3000, "2000+"),
]
KEYS = ["style", "genre", "era"]


def era(date) -> str:
    m = re.search(r"(\d{3,4})", str(date or ""))
    if not m:
        return "no date"
    y = int(m.group(1))
    return next((label for lo, hi, label in ERA_EDGES if lo <= y < hi), "no date")


def frame(csv) -> pd.DataFrame:
    df = pd.read_csv(csv, dtype=str, keep_default_na=False)
    df["id"] = "wikiart:" + df["filename"].str.rsplit(".", n=1).str[0]
    df["style"] = df["style"].replace("", "(none)")
    df["genre"] = df["genre"].replace("", "(none)")
    df["era"] = df["date"].map(era)
    return df.sort_values("id").reset_index(drop=True)


def allocate(sizes: Counter, n: int) -> dict:
    """Proportional allocation with largest-remainder rounding; ties broken by stratum name (deterministic)."""
    total = sum(sizes.values())
    exact = {k: n * v / total for k, v in sizes.items()}
    alloc = {k: int(x) for k, x in exact.items()}
    short = n - sum(alloc.values())
    for k in sorted(exact, key=lambda k: (-(exact[k] - alloc[k]), str(k)))[:short]:
        alloc[k] += 1
    return alloc


def marginals(pop: pd.DataFrame, sample: pd.DataFrame) -> dict:
    out = {}
    for k in KEYS:
        p = pop[k].value_counts(normalize=True)
        s = sample[k].value_counts(normalize=True).reindex(p.index, fill_value=0)
        diff = (s - p).abs()
        out[k] = {
            "categories": int(p.size),
            "in_sample": int((s > 0).sum()),
            "max_abs_diff_pp": round(float(diff.max()) * 100, 3),
            "worst": str(diff.idxmax()),
            "missing_from_sample": [str(c) for c in p.index[s == 0]][:20],
        }
    return out


def stratified_ids(n: int, seed: int) -> set[str]:
    out_dir = paths.data_dir() / "tags" / "samples"
    path = out_dir / f"wikiart-n{n}-seed{seed}.json"
    if path.exists():  # same selection on every rerun
        return set(json.loads(path.read_text())["ids"])
    df = frame(paths.data_dir() / "raw" / "wikiart" / "imagesinfo.csv")
    if n >= len(df):
        return set(df["id"])
    groups = {k: g for k, g in df.groupby(KEYS, sort=True)}
    alloc = allocate(Counter({k: len(g) for k, g in groups.items()}), n)
    rnd = random.Random(seed)
    picked = []
    for k in sorted(groups):
        if alloc[k]:
            picked += rnd.sample(list(groups[k]["id"]), alloc[k])
    sample = df[df["id"].isin(set(picked))]
    report = {
        "n": n,
        "seed": seed,
        "population": len(df),
        "strata": KEYS,
        "cells": len(groups),
        "cells_sampled": sum(1 for v in alloc.values() if v),
        "marginals": marginals(df, sample),
        "ids": sorted(picked),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=1, ensure_ascii=False))
    log(
        "sample",
        n=len(picked),
        seed=seed,
        cells=report["cells"],
        cells_sampled=report["cells_sampled"],
        **{f"{k}_max_diff_pp": v["max_abs_diff_pp"] for k, v in report["marginals"].items()},
        out=str(path),
    )
    return set(picked)
