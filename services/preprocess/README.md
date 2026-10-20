# preprocess

Turns raw records into the catalog: one `Artwork` per painting. Owner: Alex.

`map_aic_record()` maps each AIC record (strips HTML from descriptions, merges subject and theme terms, builds the 400-px IIIF image URL). With `DOWNLOAD_IMAGES=1` it downloads every image (about one per second, three retries each). `manifest.json` is written last, so a run that stops midway never looks finished.

| | |
| --- | --- |
| Reads | the newest snapshot in `data/raw/aic/` (or `data/raw/fixture/`) |
| Writes | `data/processed/<v>/artworks.parquet`, `images/<id>.jpg`, `manifest.json` (counts, catalog sha256, git commit, snapshot used) |
| Skips when | `manifest.json` exists |
| Settings | `DATA_VERSION`, `INGEST_MODE`, `DOWNLOAD_IMAGES` |

## Run it

Needs a raw snapshot from ingest (`data/raw/aic/` or `data/raw/fixture/`). It skips if the version's `manifest.json` already exists.

```bash
DATA_VERSION=fixture INGEST_MODE=fixture DOWNLOAD_IMAGES=1 docker compose up --build --no-deps preprocess
DATA_VERSION=data-v2 INGEST_MODE=aic DOWNLOAD_IMAGES=1 docker compose up --build --no-deps preprocess
make test-preprocess                                                   # this service's tests
```

`src/build_fixture.py` regenerates `fixtures/artworks_sample.jsonl` from AIC through the same mapping:
`cd services/preprocess && uv run --env-file ../../.env python -m src.build_fixture`.
