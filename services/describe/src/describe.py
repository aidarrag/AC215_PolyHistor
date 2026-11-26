"""

Generated catalog descriptions for WikiArt paintings, written locally by Gemma 4 (MLX). Owner: Kyle.

Runs on a Mac with Apple Silicon, not in Docker: MLX needs the Apple GPU, which containers can't reach.

Sample   10% of each WikiArt style (at least 10, or the whole style if it has fewer), drawn at random with a fixed
         seed: the same CSV and seed always select the same paintings. They are described in a shuffled order, so a
         run stopped halfway still covers every style.
Prompt   prompts/<version>.txt, filled with what WikiArt has (title, artist, date, style, genre); the model also
         sees the image, shrunk to at most 768 px.
Output   data/descriptions/<version>/wikiart.jsonl, one line per painting:
           {"artwork_id", "description", "description_source": "generated", "model", "prompt_version",
            "basis": "image+metadata", "finish_reason", "seconds"}
         data/descriptions/<version>/sample.json: the selection (settings, counts per style, ids)
Resume   Paintings already in the output are skipped: stop any time (Ctrl+C) and run the same command again to resume.
         A painting whose image is missing or unreadable is skipped, and not described from its metadata alone
        and is listed at the end.

Run:  make describe ARGS="--dry-run"       the sample only: how many paintings per style, no model
      make describe ARGS="--limit 20"      a few, to check the output
      make describe                        the whole sample (about 10,500 paintings, ~15 h at ~5 s each)

"""

import argparse
import contextlib
import json
import time
from pathlib import Path

import pandas as pd
from PIL import Image

MODEL = "mlx-community/gemma-4-26b-a4b-it-4bit"
PROMPTS = Path(__file__).resolve().parents[1] / "prompts"
DATA = Path(__file__).resolve().parents[3] / "data"
IMAGE_MAX_SIDE = 768  # WikiArt originals can be thousands of pixels; the model sees far fewer
MAX_TOKENS = 400  # ~100 words needs ~140; room to finish the sentence


def load_wikiart(data: Path) -> pd.DataFrame:
    csv = data / "raw" / "wikiart" / "imagesinfo.csv"
    if not csv.exists():
        raise SystemExit(f"{csv} not found: get WikiArt with `make pull-data`")
    df = pd.read_csv(csv, dtype=str, keep_default_na=False)
    df["artwork_id"] = "wikiart:" + df["filename"].str.rsplit(".", n=1).str[0]  # as services/tag names them
    df["style"] = df["style"].replace("", "(none)")
    df["date"] = df["date"].str.replace(r"\.0$", "", regex=True)  # "1955.0" -> "1955"
    return df


def select(df: pd.DataFrame, fraction: float, minimum: int, seed: int) -> pd.DataFrame:
    """fraction of every style (at least `minimum`, or all of a smaller style), then shuffled together."""
    picks = [
        group.sample(n=min(len(group), max(minimum, round(len(group) * fraction))), random_state=seed)
        for _, group in df.groupby("style", sort=True)
    ]
    return pd.concat(picks).sample(frac=1, random_state=seed)


def details(row) -> str:
    parts = [
        f"Title: {row.title.strip()}." if row.title.strip() else "",
        f"Artist: {row.artist}{', ' + row.date if row.date else ''}." if row.artist else "",
        f"Style: {row.style}." if row.style != "(none)" else "",
        f"Genre: {row.genre}." if row.genre else "",
    ]
    return " ".join(p for p in parts if p)


def already_done(out: Path) -> set[str]:
    """Ids already described; a half-written last line (the run was killed mid-write) is ignored and redone."""
    done = set()
    if out.exists():
        for line in out.read_text().splitlines():
            with contextlib.suppress(ValueError, KeyError):
                done.add(json.loads(line)["artwork_id"])
    return done


def open_image(path: Path) -> Image.Image:
    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((IMAGE_MAX_SIDE, IMAGE_MAX_SIDE))
        return im


def hours(seconds: float) -> str:
    return f"{seconds / 3600:.1f} h" if seconds >= 3600 else f"{seconds / 60:.0f} min"


def main() -> None:
    parser = argparse.ArgumentParser(description="Generated catalog descriptions for a WikiArt sample (Gemma 4, MLX)")
    parser.add_argument("--version", default="desc-v1", help="prompt version: prompts/<version>.txt (default desc-v1)")
    parser.add_argument("--fraction", type=float, default=0.10, help="share of each style (default 0.10)")
    parser.add_argument("--minimum", type=int, default=10, help="at least this many per style (default 10)")
    parser.add_argument("--seed", type=int, default=215)
    parser.add_argument("--limit", type=int, default=0, help="describe at most this many in this run")
    parser.add_argument("--dry-run", action="store_true", help="write sample.json and print counts; no model")
    parser.add_argument("--data-dir", type=Path, default=DATA)
    parser.add_argument("--model", default=MODEL)
    args = parser.parse_args()

    prompt_template = (PROMPTS / f"{args.version}.txt").read_text().strip()
    df = load_wikiart(args.data_dir)
    sample = select(df, args.fraction, args.minimum, args.seed)
    out_dir = args.data_dir / "descriptions" / args.version
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "wikiart.jsonl"

    per_style = {
        style: {"wikiart": int((df["style"] == style).sum()), "sample": int(n)}
        for style, n in sample["style"].value_counts().sort_index().items()
    }
    (out_dir / "sample.json").write_text(
        json.dumps(
            {
                "version": args.version,
                "fraction": args.fraction,
                "minimum": args.minimum,
                "seed": args.seed,
                "wikiart_paintings": len(df),
                "sample": len(sample),
                "styles": len(per_style),
                "per_style": per_style,
                "artwork_ids": sample["artwork_id"].tolist(),
            },
            indent=1,
            ensure_ascii=False,
        )
    )

    done = already_done(out)
    todo = sample[~sample["artwork_id"].isin(done)]
    goal = min(args.limit, len(todo)) if args.limit else len(todo)  # paintings to describe (skips don't count)
    print(
        f"sample: {len(sample):,} of {len(df):,} WikiArt paintings across {len(per_style)} styles "
        f"({args.fraction:.0%} of each, at least {args.minimum}); already described: {len(done & set(sample['artwork_id'])):,}; "
        f"this run: {goal:,}  -> {out}",
        flush=True,
    )
    if args.dry_run or todo.empty:
        return

    from mlx_vlm import generate, load
    from mlx_vlm.prompt_utils import apply_chat_template

    model, processor = load(args.model)
    images = args.data_dir / "raw" / "wikiart" / "images"
    skipped, seconds = [], []
    try:
        with out.open("a") as f:
            for row in todo.itertuples():
                if len(seconds) == goal:
                    break
                try:
                    image = open_image(images / row.filename)
                except (OSError, ValueError) as err:  # missing, truncated or not an image
                    skipped.append(f"{row.artwork_id}: {type(err).__name__}")
                    continue
                prompt = apply_chat_template(
                    processor, model.config, prompt_template.format(details=details(row)), num_images=1
                )
                started = time.time()
                result = generate(model, processor, prompt, image=[image], max_tokens=MAX_TOKENS, temperature=0.0)
                seconds.append(time.time() - started)
                f.write(
                    json.dumps(
                        {
                            "artwork_id": row.artwork_id,
                            "description": " ".join(result.text.split()),
                            "description_source": "generated",
                            "model": args.model,
                            "prompt_version": args.version,
                            "basis": "image+metadata",
                            "finish_reason": result.finish_reason,
                            "seconds": round(seconds[-1], 2),
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
                f.flush()
                left = (goal - len(seconds)) * sum(seconds) / len(seconds)
                print(
                    f"{len(seconds):,}/{goal:,}  {seconds[-1]:4.1f} s  {hours(left)} left  "
                    f"{row.artwork_id}  {row.title.strip()[:50]}",
                    flush=True,
                )
    except KeyboardInterrupt:
        print("\nstopped: run the same command again to carry on", flush=True)
    if seconds:
        print(f"described {len(seconds):,} in {hours(sum(seconds))} ({sum(seconds) / len(seconds):.1f} s each)")
    if skipped:
        print(f"skipped {len(skipped)} (image missing or unreadable):\n  " + "\n  ".join(skipped))


if __name__ == "__main__":
    main()
