"""Test a tagging prompt on a small fixed eval set before a full run. Owner: Alex.

Follows the evaluation process in L7 (Agents II, "The Evaluation Process"):
  fixed eval set      services/tag/eval/eval_set.json: 40 paintings (20 AIC, 20 WikiArt) with the failures
                      found in the tags-v1 run and the acceptable answers ("expect") where they are clear
  change one layer    a new prompt file in services/tag/prompts/ (or --model), never both at once
  run k times         --runs 2 by default: the model is not deterministic, so consistency is measured too
  compare to baseline tags-v1 = the production tags already on disk, so the baseline costs nothing
  keep traces         every run is saved, whether the variant wins or not
Requests are batched as in a full run: one AIC painting with its image per request, WikiArt metadata 20 at a time.

Usage (from services/tag; or make tag-eval PROMPT=tags-v2a):
  python -m src.evaluate --prompt tags-v2a [--runs 2] [--model claude-haiku-5-5]
  python -m src.evaluate --report-only              rebuild the reports from saved runs
Writes
  data/tag_eval/<variant>/run-<k>.jsonl, run-<k>.meta.json      traces (git-ignored, not versioned: outside data/tags)
  reports/ms3/tagging-eval/<variant>.md                          every painting's tags beside the baseline
  reports/ms3/tagging-eval/summary.md                            one row per variant: commit this
"""

import argparse
import hashlib
import itertools
import json
import os
import statistics
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from polyhistor_schema import paths
from polyhistor_schema.logging import log

from . import main as tagger

EVAL_SET = Path(__file__).resolve().parents[1] / "eval" / "eval_set.json"
EVAL_DIR = paths.data_dir() / "tag_eval"  # outside data/tags, which DVC versions
REPORT_DIR = paths.REPO_ROOT / "reports" / "ms3" / "tagging-eval"
BASELINE = "tags-v1 (production)"
# Claude Haiku 5.5 list prices, $ per million tokens (prompts under 100k tokens); the Batch API halves them
PRICE_IN = float(os.environ.get("TAG_PRICE_IN", "0.10"))
PRICE_OUT = float(os.environ.get("TAG_PRICE_OUT", "0.50"))
FULL_RUN = {"aic": 1255, "wikiart": 103250}  # paintings a full run would tag
COMPARE_FIELDS = ["subjects", "themes", "context", "mood"]  # the viewer's "all tags", present in every version
MATERIAL_WORDS = ("ink", "paper", "silk", "seal", "brush", "gold ground", "gold leaf", "scroll", "canvas", "mounting")
CALM = {"serene", "contemplative"}


# ---------------------------------------------------------------------------- running a variant
def load_cases() -> tuple[list[dict], dict]:
    cases = json.loads(EVAL_SET.read_text())["cases"]
    wanted = {c["id"] for c in cases}
    items = {i["id"]: i for i in tagger.load_aic(all_records=True) if i["id"] in wanted}
    items.update({i["id"]: i for i in tagger.load_wikiart() if i["id"] in wanted})
    missing = wanted - set(items)
    if missing:
        raise SystemExit(f"eval ids not in the local data: {sorted(missing)} (make pull-data?)")
    return cases, items


def run_once(prompt: dict, model: str, items: list[dict], workers: int) -> tuple[list[dict], dict]:
    """Tag the eval set once, batched like a full run. Returns (records, meta)."""
    with_image = [i for i in items if i["image"] is not None]  # one per request, as in a full run
    without = [i for i in items if i["image"] is None]
    batches = [[i] for i in with_image] + [without[k : k + 20] for k in range(0, len(without), 20)]
    start, records, usage, failures = time.time(), [], Counter(), []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for batch, fut in zip(
            batches, [pool.submit(tagger.tag_batch, b, prompt, model) for b in batches], strict=False
        ):
            try:
                recs, use = fut.result()
            except Exception as err:
                failures.append({"first_id": batch[0]["id"], "error": f"{type(err).__name__}: {str(err)[:300]}"})
                continue
            records += recs
            usage.update(use)
    return records, {"seconds": round(time.time() - start, 1), "requests": len(batches), **usage, "failures": failures}


def run_variant(prompt_version: str, model: str, runs: int, workers: int) -> str:
    prompt = tagger.load_prompt(prompt_version)
    variant = prompt_version if model == tagger.MODEL else f"{prompt_version}@{model}"
    cases, items = load_cases()
    out = EVAL_DIR / variant
    out.mkdir(parents=True, exist_ok=True)
    first = 1 + max([int(p.stem.split("-")[1]) for p in out.glob("run-*.jsonl")] or [0])
    digest = hashlib.sha256((tagger.PROMPTS_DIR / f"{prompt_version}.json").read_bytes()).hexdigest()[:12]
    for k in range(first, first + runs):
        log("tag-eval", variant=variant, run=k, paintings=len(cases))
        records, meta = run_once(prompt, model, [items[c["id"]] for c in cases], workers)
        with (out / f"run-{k}.jsonl").open("w") as f:
            for r in records:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        meta.update(
            variant=variant,
            prompt_version=prompt_version,
            prompt_sha256=digest,
            model=model,
            run=k,
            finished=datetime.now(UTC).isoformat(timespec="seconds"),
            returned=len(records),
        )
        (out / f"run-{k}.meta.json").write_text(json.dumps(meta, indent=1))
        log(
            "tag-eval",
            variant=variant,
            run=k,
            returned=len(records),
            failures=len(meta["failures"]),
            seconds=meta["seconds"],
            input_tokens=meta.get("input_tokens"),
            output_tokens=meta.get("output_tokens"),
        )
        if not records:
            raise SystemExit(
                f"every request failed, e.g. {meta['failures'][0]['error']}: fix that and rerun "
                "(failed runs are left out of the reports)"
            )
    return variant


# ---------------------------------------------------------------------------- loading saved runs
def read_jsonl(path: Path, ids: set) -> dict:
    rows = {}
    if path.exists():
        for line in path.open():
            if line.strip():
                r = json.loads(line)
                if r["artwork_id"] in ids:
                    rows[r["artwork_id"]] = r
    return rows


def load_variants(ids: set) -> dict:
    """{variant: {"runs": [ {id: record} ], "metas": [meta]}}; the baseline first, then by first run date."""
    base = {
        **read_jsonl(tagger.tags_path("aic", "tags-v1"), ids),
        **read_jsonl(tagger.tags_path("wikiart", "tags-v1"), ids),
    }
    variants = {BASELINE: {"runs": [base], "metas": []}} if base else {}
    found = []
    for d in (p for p in EVAL_DIR.iterdir() if p.is_dir()) if EVAL_DIR.exists() else []:
        metas = [
            json.loads(p.read_text())
            for p in sorted(d.glob("run-*.meta.json"), key=lambda p: int(p.stem.split("-")[1].split(".")[0]))
        ]
        metas = [m for m in metas if m.get("returned")]  # a run where every request failed is not data
        if metas:
            runs = [read_jsonl(d / f"run-{m['run']}.jsonl", ids) for m in metas]
            found.append((metas[0]["finished"], d.name, {"runs": runs, "metas": metas}))
    for _, name, v in sorted(found):
        variants[name] = v
    return variants


# ---------------------------------------------------------------------------- metrics
def as_list(r: dict | None, field: str) -> list[str]:
    """A record's field as a list. tags-v1 mood is free text ("serene, contemplative"), so it is split."""
    value = (r or {}).get(field)
    if value is None:
        return []
    if isinstance(value, list):
        return [v for v in value if v]
    if field == "mood":
        return [w.strip() for w in str(value).replace(" and ", ",").split(",") if w.strip()]
    return [value]


def tag_set(r: dict, fields=COMPARE_FIELDS) -> set:
    return {f"{f}:{t.lower()}" for f in fields for t in as_list(r, f)}


def jaccard(a: set, b: set) -> float | None:
    return len(a & b) / len(a | b) if a | b else None


def mean(xs):
    xs = [x for x in xs if x is not None]
    return statistics.mean(xs) if xs else None


def score_run(run: dict, cases: list[dict]) -> dict:
    m = {"returned": len(run) / len(cases)}
    for field in ("object_type", "period", "mood"):
        hits = [
            bool(set(as_list(run[c["id"]], field)) & set(c["expect"][field]))
            for c in cases
            if field in c["expect"] and c["id"] in run and field in run[c["id"]]
        ]
        m[f"{field}_acc"] = mean(hits) if hits else None
    moods = Counter(w.lower() for r in run.values() for w in as_list(r, "mood"))
    total = sum(moods.values()) or 1
    m["distinct_moods"] = len(moods)
    m["top_mood"] = f"{moods.most_common(1)[0][0]} {moods.most_common(1)[0][1] / total:.0%}" if moods else "–"
    m["calm_share"] = mean([bool(CALM & {w.lower() for w in as_list(r, "mood")}) for r in run.values()])
    sets = [tag_set(r) for r in run.values()]
    pairs = [jaccard(a, b) for a, b in itertools.combinations(sets, 2)]
    m["mean_overlap"] = mean(pairs)
    m["near_dups"] = sum(1 for p in pairs if p is not None and p >= 0.6)
    a, b = run.get("wikiart:32145"), run.get("wikiart:20304")
    m["series_pair"] = jaccard(tag_set(a), tag_set(b)) if a and b else None
    subjects = [s.lower() for r in run.values() for s in as_list(r, "subjects")]
    m["material_subjects"] = mean([any(w in s for w in MATERIAL_WORDS) for s in subjects]) if subjects else 0.0
    m["subjects_per_painting"] = len(subjects) / max(len(run), 1)
    return m


def consistency(runs: list[dict]) -> dict:
    """Run-to-run agreement on the same painting (needs 2+ runs)."""
    if len(runs) < 2:
        return {}
    out = {}
    for field in ("subjects", "themes"):
        out[f"{field}_consistency"] = mean(
            [
                jaccard(set(map(str.lower, as_list(a[i], field))), set(map(str.lower, as_list(b[i], field))))
                for a, b in itertools.combinations(runs, 2)
                for i in set(a) & set(b)
            ]
        )
    enum_fields = [f for f in ("object_type", "period", "mood") if any(f in r for run in runs for r in run.values())]
    agree = [
        set(as_list(a[i], f)) == set(as_list(b[i], f))
        for a, b in itertools.combinations(runs, 2)
        for i in set(a) & set(b)
        for f in enum_fields
    ]
    out["enum_agreement"] = mean(agree)
    return out


def cost(metas: list[dict], runs: list[dict]) -> dict:
    if not metas:
        return {}
    tok_in = mean([m.get("input_tokens", 0) / max(m["returned"], 1) for m in metas])
    tok_out = mean([m.get("output_tokens", 0) / max(m["returned"], 1) for m in metas])
    per_painting = (tok_in * PRICE_IN + tok_out * PRICE_OUT) / 1e6
    # project per source: AIC requests carry an image each, WikiArt is 20 per request
    return {
        "tokens_in": tok_in,
        "tokens_out": tok_out,
        "usd_per_1k": per_painting * 1000,
        "seconds": mean([m["seconds"] for m in metas]),
        "failures": sum(len(m["failures"]) for m in metas),
    }


def summarize(variants: dict, cases: list[dict]) -> list[dict]:
    rows = []
    for name, v in variants.items():
        per_run = [score_run(r, cases) for r in v["runs"]]
        row = {"variant": name, "runs": len(v["runs"])}
        for key in per_run[0]:
            vals = [p[key] for p in per_run]
            row[key] = mean(vals) if all(isinstance(x, (int, float)) or x is None for x in vals) else vals[0]
        row.update(consistency(v["runs"]))
        row.update(cost(v["metas"], v["runs"]))
        if v["metas"]:
            row["prompt_sha256"] = v["metas"][-1]["prompt_sha256"]
            row["model"] = v["metas"][-1]["model"]
        rows.append(row)
    return rows


# ---------------------------------------------------------------------------- reports
def fmt(x, kind="pct"):
    if x is None:
        return "–"
    if isinstance(x, str):
        return x
    return {"pct": f"{x:.0%}", "num": f"{x:.1f}", "int": f"{x:.0f}", "usd": f"${x:.3f}"}[kind]


COLUMNS = [  # (key, header, format, what it means)
    ("object_type_acc", "type acc", "pct", "object_type matches 'expect' (calligraphy, prints, covers...)"),
    ("period_acc", "period acc", "pct", "period matches 'expect'"),
    ("mood_acc", "mood hit", "pct", "mood overlaps 'expect' on the 4 cases that have one"),
    ("distinct_moods", "moods", "int", "distinct mood words used across the 40"),
    ("top_mood", "top mood", "pct", "most frequent mood word and its share"),
    (
        "calm_share",
        "serene/contempl.",
        "pct",
        "paintings whose mood includes serene or contemplative (v1: the cluster)",
    ),
    (
        "mean_overlap",
        "mean overlap",
        "pct",
        "mean tag overlap between any two different paintings: lower = more distinctive",
    ),
    ("near_dups", "pairs ≥60%", "int", "pairs of different paintings sharing ≥60% of their tags"),
    (
        "series_pair",
        "Untitled pair",
        "pct",
        "overlap of the two kiri nichol 'Untitled' works: same artist, style, date and no image, so identical tags are expected until images are sent",
    ),
    (
        "material_subjects",
        "material subj.",
        "pct",
        "subjects that are materials/format (ink, paper, seal...): should be 0",
    ),
    ("subjects_consistency", "subj. stable", "pct", "same painting, two runs: subject overlap"),
    ("enum_agreement", "enum stable", "pct", "same painting, two runs: identical type/period/mood"),
    ("tokens_in", "tok in", "int", "input tokens per painting"),
    ("tokens_out", "tok out", "int", "output tokens per painting"),
    ("usd_per_1k", "$/1k", "usd", f"$ per 1,000 paintings at ${PRICE_IN}/${PRICE_OUT} per MTok (Batch API: half)"),
]


def write_summary(rows: list[dict]) -> Path:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Tagging prompt evaluation",
        "",
        f"Eval set: `services/tag/eval/eval_set.json` (40 paintings). Baseline: `{BASELINE}`, the tags already on disk.",
        f"Updated {datetime.now(UTC):%Y-%m-%d %H:%M} UTC by `make tag-eval`. One row per variant, averaged over its runs.",
        "",
        "| variant | runs | " + " | ".join(h for _, h, _, _ in COLUMNS) + " |",
        "|---|---|" + "---|" * len(COLUMNS),
    ]
    for r in rows:
        lines.append(
            f"| {r['variant']} | {r['runs']} | " + " | ".join(fmt(r.get(k), f) for k, _, f, _ in COLUMNS) + " |"
        )
    lines += ["", "**Columns**", ""] + [f"- **{h}**: {d}" for _, h, _, d in COLUMNS]
    lines += ["", "Per-painting tags for each variant: the other files in this folder."]
    path = REPORT_DIR / "summary.md"
    path.write_text("\n".join(lines) + "\n")
    return path


def short(r: dict | None, fields: list[str]) -> str:
    if not r:
        return "*(missing)*"
    parts = []
    for f in fields:
        if as_list(r, f):
            parts.append(f"**{f}**: {', '.join(as_list(r, f))}")
    return "<br>".join(parts).replace("|", "/")


def write_detail(name: str, v: dict, base: dict, cases: list[dict], items: dict) -> Path:
    fields = list(next(iter(v["runs"][0].values()), {}).keys())
    fields = [
        f for f in fields if f not in ("artwork_id", "basis", "model", "prompt_version") and not f.endswith("_source")
    ]
    meta = v["metas"][-1] if v["metas"] else {}
    lines = [
        f"# {name}",
        "",
        f"Prompt `{meta.get('prompt_version', 'tags-v1')}` (sha256 {meta.get('prompt_sha256', '–')}), model `{meta.get('model', 'claude-haiku-5-5')}`, "
        f"{len(v['runs'])} run(s). Settings the API kept: `{meta.get('api_settings_kept', '–')}`.",
        "",
        "✓/✗ = matches the eval set's expected answer. Run 2 differences: fields whose value changed between runs.",
        "",
        "| painting | expected | baseline (tags-v1) | this variant, run 1 | run 2 differences |",
        "|---|---|---|---|---|",
    ]
    for c in cases:
        i = c["id"]
        r1 = v["runs"][0].get(i)
        marks = []
        for f, ok in c["expect"].items():
            if r1 and f in r1:
                marks.append(f"{'✓' if set(as_list(r1, f)) & set(ok) else '✗'} {f}: {' / '.join(ok)}")
            else:
                marks.append(f"{f}: {' / '.join(ok)}")
        diff = "–"
        if len(v["runs"]) > 1 and r1 and v["runs"][1].get(i):
            r2 = v["runs"][1][i]
            changed = [f for f in fields if set(map(str.lower, as_list(r1, f))) != set(map(str.lower, as_list(r2, f)))]
            diff = "<br>".join(f"{f}: {', '.join(as_list(r2, f))}" for f in changed).replace("|", "/") or "same"
        title = items[i]["meta"].get("title", "")[:50].replace("|", "/") if i in items else ""
        lines.append(
            f"| `{i}`<br>{title}<br>*{c['why']}* | {'<br>'.join(marks)} | {short(base.get(i), COMPARE_FIELDS)} | "
            f"{short(r1, fields)} | {diff} |"
        )
    path = REPORT_DIR / f"{name.replace('@', '_at_').replace(' ', '_').replace('(', '').replace(')', '')}.md"
    path.write_text("\n".join(lines) + "\n")
    return path


def report() -> None:
    cases, items = load_cases()
    variants = load_variants({c["id"] for c in cases})
    rows = summarize(variants, cases)
    summary = write_summary(rows)
    base = variants.get(BASELINE, {"runs": [{}]})["runs"][0]
    for name, v in variants.items():
        if name != BASELINE:
            write_detail(name, v, base, cases, items)
    # the same table, short, in the terminal
    keys = [
        "object_type_acc",
        "period_acc",
        "mood_acc",
        "distinct_moods",
        "calm_share",
        "mean_overlap",
        "series_pair",
        "material_subjects",
        "subjects_consistency",
        "enum_agreement",
        "usd_per_1k",
    ]
    heads = {k: h for k, h, _, _ in COLUMNS}
    forms = {k: f for k, _, f, _ in COLUMNS}
    print(f"\n{'variant':34}" + "".join(f"{heads[k][:12]:>14}" for k in keys))
    for r in rows:
        print(f"{r['variant'][:34]:34}" + "".join(f"{fmt(r.get(k), forms[k]):>14}" for k in keys))
    print(f"\nreports: {summary.parent}/")


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate a tagging prompt on the fixed eval set")
    parser.add_argument("--prompt", help="prompt version in services/tag/prompts/ (e.g. tags-v2a)")
    parser.add_argument("--model", default=tagger.MODEL)
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--report-only", action="store_true")
    args = parser.parse_args()
    if not args.report_only:
        if not args.prompt:
            parser.error("--prompt is required unless --report-only")
        run_variant(args.prompt, args.model, args.runs, args.workers)
    report()


if __name__ == "__main__":
    main()
