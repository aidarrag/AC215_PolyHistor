# describe

Generated catalog descriptions for WikiArt paintings, which have none, written locally by Gemma 4 so they cost nothing but time. Owner: Kyle.

Runs on a Mac with Apple Silicon, **not in Docker**: the model runs on MLX, which needs the Apple GPU, and containers can't reach it.

| | |
| --- | --- |
| Reads | `data/raw/wikiart/imagesinfo.csv` and `images/` (`make pull-data`) |
| Writes | `data/descriptions/<version>/wikiart.jsonl`, one line per painting; `sample.json`, the selection |
| Model | `mlx-community/gemma-4-26b-a4b-it-4bit` (about 15 GB, downloaded on the first run to `~/.cache/huggingface`); needs about 20 GB of free memory |
| Speed | about 5 s per painting on an M5 (measured on 30 AIC paintings): about 12 h for the full sample |
| Settings | `--version` (prompt file, default `desc-v1`), `--fraction` (0.10), `--minimum` (10), `--seed` (215), `--limit`, `--dry-run` |

## How it works

1. **Sample.** 10% of each WikiArt style, at least 10 (or the whole style if it has fewer), drawn with a fixed seed: the same CSV and seed always select the same paintings. They are described in a shuffled order, so a run stopped halfway still covers every style.
2. **Describe.** Gemma sees the image (shrunk to at most 768 px) and what WikiArt knows: title, artist, date, style, genre. The prompt ([`prompts/desc-v1.txt`](prompts/desc-v1.txt)) asks for one paragraph of about 100 words on what the painting depicts, its composition, colour and mood, and forbids facts the image and details don't support. A painting whose image is missing or unreadable is skipped and listed, never described from metadata alone.
3. **Save.** Each description is appended as it's written, so the run can stop at any time (Ctrl+C) and resume with the same command:
   ```json
   {"artwork_id": "wikiart:1190", "description": "This portrait depicts a middle-aged man from the chest up, ...",
    "description_source": "generated", "model": "mlx-community/gemma-4-26b-a4b-it-4bit", "prompt_version": "desc-v1",
    "basis": "image+metadata", "finish_reason": "stop", "seconds": 5.2}
   ```

4. **Tidy.** Small 4-bit model sometimes garbles the end of a word, always the same few ("somber" as "somい" or "somress", "gazes" as "gazés"): 75 of 10,660 in `desc-v1`.  [`src/tidy.py`](src/tidy.py) replaces each with the word it meant, drops the repeat where the model then wrote it correctly, and strips markdown italics from titles (in 76). Prints every change.

**Layered like the tags.** Descriptions are their own versioned folder (`data/descriptions/desc-v1/`, pushed with `make push-data`), so no catalog changes when they do. The `data-v2` catalog merges them in with `description_source` kept, so search and the agents can tell a generated description from a curator's. A better prompt is a new file (`prompts/desc-v2.txt`) and a new folder; `desc-v1` stays in the bucket.

## Instructions to run

```bash
make describe ARGS="--dry-run"      # the sample only: how many paintings per style (writes sample.json, no model)
make describe ARGS="--limit 20"     # a few, to check the output
make describe                       # everything left in the sample; stop with Ctrl+C, run again to carry on
make describe-tidy ARGS="--dry-run" # after the run: the fixes it would make; then without --dry-run to apply them
```

**Tests** (`tests/`): everything but the model, with a fake `mlx_vlm` for whole runs. `make test-describe` runs them in the
preprocess container with coverage, as CI does. On a Mac, in this folder, `uv run --with pytest python -m pytest tests` runs
them in the real environment, and `-m system` adds the one test that loads Gemma (about 15 GB, a minute or two).

If it fails with `ModuleNotFoundError` and the repo is in an iCloud-synced folder (e.g. `~/Documents`), iCloud has hidden files in `.venv`: run `chflags -R nohidden services/describe/.venv` and try again.
