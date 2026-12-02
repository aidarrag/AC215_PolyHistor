"""Tag paintings with Claude Haiku: object type, subjects, themes, mood, period, place, context. Owner: Alex.

Pattern: the Cheese Quiz tutorial (L6 T1, Step 7 "Structured Output"): a system prompt, a JSON schema the model
must fill (output_config json_schema; the fixed vocabularies become enums), json.loads on the reply. The client is
created once and results are appended to a JSONL file, as in the llm-rag cli.py. Thinking is off: tagging needs no
reasoning, and thinking tokens would eat the output budget.

Sources
  aic       data/processed/<DATA_VERSION>/artworks.parquet, image + metadata (--all for every painting; the
            default skips paintings AIC already describes well)
  wikiart   data/raw/wikiart/imagesinfo.csv, image + metadata (20 paintings per request when an image is missing)

Prompts are versioned data: services/tag/prompts/<version>.json (system prompt + fields + vocabularies).
Output: data/tags/<version>/<source>-<DATA_VERSION or wikiart>.jsonl, one line per painting:
  {"artwork_id", <the prompt's fields>, "basis": "image+metadata" | "metadata", "model", "prompt_version"}
Reruns skip paintings already in the output file, so an interrupted run resumes.

Run:  make tag SOURCE=aic PROMPT=tags-v2c ARGS="--limit 20"      a few paintings, one request at a time
      make tag-batch SOURCE=wikiart PROMPT=tags-v2c              the same through the Message Batches API (src/batch.py)
      make tag-eval PROMPT=tags-v2c                              a prompt against the 40-painting eval set (src/evaluate.py)
"""

import argparse
import base64
import io
import json
import os
import time
from pathlib import Path

import pandas as pd
from polyhistor_schema import Artwork, paths
from polyhistor_schema.logging import log

MODEL = os.environ.get("TAG_MODEL", "claude-haiku-5-5")
WIKIART_CSV = paths.data_dir() / "raw" / "wikiart" / "imagesinfo.csv"
PROMPTS_DIR = Path(__file__).resolve().parents[1] / "prompts"

_client = None


def client():
    """Created once, like llm_client in the llm-rag tutorial. Reads ANTHROPIC_API_KEY from the environment."""
    global _client
    if _client is None:
        import anthropic

        _client = anthropic.Anthropic(max_retries=5)  # the SDK retries 429/5xx with exponential backoff
    return _client


# ---------------------------------------------------------------------------- prompt and output
def build_schema(fields: dict) -> dict:
    """JSON schema for one reply; the vocabularies become enums, so the API rejects anything off-list."""
    props = {"id": {"type": "string"}}
    for name, f in fields.items():
        enum = {"enum": f["values"]} if "values" in f else {}
        props[name] = {
            "list": {"type": "array", "items": {"type": "string"}},
            "text": {"type": "string"},
            "enum": {"type": "string", **enum},
            "enum_list": {"type": "array", "items": {"type": "string", **enum}},
        }[f["kind"]]
    item = {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}
    return {
        "type": "object",
        "properties": {"paintings": {"type": "array", "items": item}},
        "required": ["paintings"],
        "additionalProperties": False,
    }


def load_prompt(version: str) -> dict:
    path = PROMPTS_DIR / f"{version}.json"
    if not path.exists():
        raise SystemExit(f"no prompt {path.name}; have: {sorted(p.stem for p in PROMPTS_DIR.glob('*.json'))}")
    prompt = json.loads(path.read_text())
    prompt["system_text"] = "\n".join(prompt["system"])
    prompt["schema"] = build_schema(prompt["fields"])
    return prompt


def clean(fields: dict, tags: dict, meta: dict | None = None) -> dict:
    """Apply each field's rules: lowercase, aliases, length caps, drop off-list values (should not happen).

    A field with "from_meta": {"key": "style", "map": {...}} takes its value from the metadata when the map
    knows it (e.g. WikiArt style "Rococo" -> period "rococo"), overriding the model; <field>_source records which.
    """
    out = {}
    for name, f in fields.items():
        value = tags.get(name)
        many = f["kind"] in ("list", "enum_list")
        values = (value or []) if many else [value]  # a missing list field is an empty list, not an error
        values = [v.strip() for v in values if isinstance(v, str) and v.strip()]
        if f.get("lower"):
            values = [v.lower() for v in values]
        if "aliases" in f:
            values = [f["aliases"].get(v.lower(), v) for v in values]
        if "values" in f:
            values = [v for v in values if v in f["values"]]
        values = list(dict.fromkeys(values))[: f.get("max", 99)]  # dedupe, keep order
        out[name] = values if many else (values[0] if values else None)
        if "from_meta" in f:
            known = f["from_meta"]["map"].get((meta or {}).get(f["from_meta"]["key"]))
            if known:
                out[name] = [known] if many else known
            out[f"{name}_source"] = "metadata" if known else "model"
    return out


def tags_path(source: str, version: str) -> Path:
    name = f"{source}-{paths.data_version() if source == 'aic' else 'wikiart'}.jsonl"
    return paths.data_dir() / "tags" / version / name


# ---------------------------------------------------------------------------- inputs
def load_aic(all_records: bool) -> list[dict]:
    df = pd.read_parquet(paths.catalog_path())
    items = []
    for row in df.to_dict(orient="records"):
        a = Artwork.from_row(row)
        if not all_records and a.description and a.subjects:
            continue  # already well described by AIC
        image = paths.processed_dir() / a.image_local_path if a.image_local_path else None
        items.append(
            {
                "id": a.artwork_id,
                "meta": {
                    "title": a.title,
                    "artist": a.artist,
                    "date": a.date_display,
                    "medium": a.medium,
                    "style": a.style,
                    "place_of_origin": a.place_of_origin,
                    "aic_subjects": a.subjects or None,
                },
                "image": image if image and image.exists() else None,
            }
        )
    return items


def load_wikiart() -> list[dict]:
    if not WIKIART_CSV.exists():
        raise SystemExit(f"{WIKIART_CSV} not found: copy imagesinfo.csv there (it is versioned with DVC)")
    images_dir = os.environ.get("WIKIART_IMAGES_DIR")
    df = pd.read_csv(WIKIART_CSV, dtype=str).fillna("")
    items = []
    for r in df.to_dict(orient="records"):
        date = r["date"][:-2] if r["date"].endswith(".0") else r["date"]  # "1955.0" -> "1955"
        image = Path(images_dir) / r["filename"] if images_dir else None
        items.append(
            {
                "id": f"wikiart:{Path(r['filename']).stem}",
                "meta": {
                    k: v
                    for k, v in {
                        "title": r["title"].strip(),
                        "artist": r["artist"],
                        "date": date,
                        "style": r["style"],
                        "genre": r["genre"],
                    }.items()
                    if v
                },
                "image": image if image and image.exists() else None,
            }
        )
    return items


def image_block(path: Path, max_side: int = 512) -> dict:
    """JPEG at most max_side pixels on its longest side (AIC images are already 400px)."""
    from PIL import Image

    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=85)
    data = base64.standard_b64encode(buf.getvalue()).decode()
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}}


# ---------------------------------------------------------------------------- one request
def request_params(prompt: dict, batch: list[dict], model: str = MODEL) -> dict:
    """The messages.create arguments for one batch of paintings: each image (if any) followed by its metadata as
    JSON, the system prompt, the JSON schema, thinking off. The batch mode (src/batch.py) sends exactly these.
    An image that cannot be read (data-v1 has one truncated download, aic:27954) is left out and the painting is
    tagged from its metadata, so its basis says "metadata".
    """
    content = []
    for item in batch:
        if item["image"] is not None:
            try:
                content.append(image_block(item["image"]))
            except OSError as err:
                log(
                    "tag",
                    level="warning",
                    artwork_id=item["id"],
                    message="unreadable image; metadata only",
                    error=str(err)[:120],
                )
                item["image"] = None
        content.append({"type": "text", "text": json.dumps({"id": item["id"], **item["meta"]}, ensure_ascii=False)})
    return dict(
        model=model,
        max_tokens=400 * len(batch) + 600,
        system=prompt["system_text"],
        messages=[{"role": "user", "content": content}],
        thinking={"type": "disabled"},
        output_config={"format": {"type": "json_schema", "schema": prompt["schema"]}},
    )


def parse_reply(response) -> dict:
    if response.stop_reason == "max_tokens":
        raise RuntimeError("reply cut off at max_tokens; rerun with a smaller --batch-size")
    return json.loads("".join(b.text for b in response.content if b.type == "text"))  # as in the tutorial


def to_records(batch: list[dict], result: dict, prompt: dict, model: str = MODEL) -> list[dict]:
    """One tag record per painting the model returned; a painting it dropped is retried by the next run."""
    by_id = {p["id"]: p for p in result.get("paintings", [])}
    return [
        {
            "artwork_id": item["id"],
            **clean(prompt["fields"], by_id[item["id"]], item["meta"]),
            "basis": "image+metadata" if item["image"] is not None else "metadata",
            "model": model,
            "prompt_version": prompt["version"],
        }
        for item in batch
        if item["id"] in by_id
    ]


def tag_batch(batch: list[dict], prompt: dict, model: str = MODEL) -> tuple[list[dict], dict]:
    """One API call for a batch of paintings; returns (one tag record per painting, token usage)."""
    response = client().messages.create(**request_params(prompt, batch, model))
    usage = {"input_tokens": response.usage.input_tokens, "output_tokens": response.usage.output_tokens}
    return to_records(batch, parse_reply(response), prompt, model), usage


# ---------------------------------------------------------------------------- run
def main() -> None:
    parser = argparse.ArgumentParser(description="Tag paintings with Claude Haiku (structured output)")
    parser.add_argument("--source", choices=["aic", "wikiart"], required=True)
    parser.add_argument("--prompt", default="tags-v2c", help="prompt version in services/tag/prompts/")
    parser.add_argument("--all", action="store_true", help="aic: tag every painting, not only the under-described")
    parser.add_argument("--limit", type=int, default=0, help="tag at most N new paintings (0 = no limit)")
    parser.add_argument(
        "--sample",
        type=int,
        default=0,
        help="wikiart: only a stratified random sample of N rows (style x genre x era; src/sample.py)",
    )
    parser.add_argument("--seed", type=int, default=215, help="--sample: random seed (same seed, same rows)")
    parser.add_argument(
        "--batch-size", type=int, default=0, help="paintings per request (default: 1 with images, 20 without)"
    )
    parser.add_argument(
        "--batch",
        action="store_true",
        help="use the Message Batches API (half price, results within 24 h); rerun to check and collect",
    )
    parser.add_argument("--wait", action="store_true", help="--batch: keep checking every minute until the batch ends")
    args = parser.parse_args()

    prompt = load_prompt(args.prompt)
    items = load_aic(args.all) if args.source == "aic" else load_wikiart()
    if args.sample:
        if args.source != "wikiart":
            raise SystemExit("--sample is for --source wikiart")
        from .sample import stratified_ids

        keep = stratified_ids(args.sample, args.seed)
        items = [i for i in items if i["id"] in keep]

    out = tags_path(args.source, prompt["version"])
    out.parent.mkdir(parents=True, exist_ok=True)
    done = {json.loads(line)["artwork_id"] for line in out.open() if line.strip()} if out.exists() else set()
    todo = [i for i in items if i["id"] not in done]
    if args.limit:
        todo = todo[: args.limit]
    with_images = sum(1 for i in todo if i["image"] is not None)
    size = args.batch_size or (1 if with_images else 20)
    batches = [todo[k : k + size] for k in range(0, len(todo), size)]

    if args.batch:
        from .batch import run_batches

        run_batches(prompt, MODEL, args.source, {i["id"]: i for i in items}, batches, out, wait=args.wait)
        return

    log(
        "tag",
        source=args.source,
        model=MODEL,
        prompt_version=prompt["version"],
        candidates=len(items),
        already_tagged=len(done),
        to_tag=len(todo),
        with_images=with_images,
        requests=len(batches),
        out=str(out),
    )
    tagged, failed, start = 0, 0, time.time()
    with out.open("a") as f:
        for n, batch in enumerate(batches, 1):
            try:
                records, _ = tag_batch(batch, prompt)
            except Exception as err:  # one bad request must not stop a long run
                failed += len(batch)
                log("tag", level="warning", error=f"{type(err).__name__}: {str(err)[:200]}", first_id=batch[0]["id"])
                continue
            for r in records:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
            f.flush()
            tagged += len(records)
            if n % 50 == 0 or n == len(batches):
                log(
                    "tag",
                    progress=f"{n}/{len(batches)} requests",
                    tagged=tagged,
                    failed=failed,
                    elapsed_s=round(time.time() - start),
                )
    log("tag", status="done", source=args.source, tagged=tagged, failed_or_skipped=len(todo) - tagged, out=str(out))


if __name__ == "__main__":
    main()
