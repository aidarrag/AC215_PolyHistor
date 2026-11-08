# preprocess

Turns raw records into the catalog: one `Artwork` per painting, from two sources. Owner: Alex.

**AIC.** `map_aic_record()` maps each AIC record (strips HTML from descriptions, merges subject and theme terms, builds the 400-px IIIF image URL; `description_source: "catalog"`). With `DOWNLOAD_IMAGES=1` it downloads every image (about one per second, three retries each), reusing files another built version already has.

**WikiArt** (`WIKIART_SOURCE`). `map_wikiart_row()` turns a row of `data/raw/wikiart/imagesinfo.csv` into the same shape: title, artist, year (parsed from the date), style, the genre as the one `subjects` term (so `find_paintings(tag="portrait")` works), the generated description from `data/descriptions/<DESC_VERSION>/wikiart.jsonl` (services/describe, Kyle; `description_source: "generated"`) when there is one, and the image copied from the raw folder as `images/wikiart-<n>.jpg` (AIC files are `images/<n>.jpg` and the numbers overlap). `rights_status` says "public domain by date" only for works before 1930; later or undated ones are "unclear (may be in copyright)", which is what the public showcase should filter on.

| `WIKIART_SOURCE` | WikiArt rows | Version |
| --- | --- | --- |
| `none` (default) | none | data-v1 (AIC only) |
| `described` | the paintings with a description in `DESC_VERSION` (desc-v1: 10,660, 10% of every style) | data-v2 |
| `all` | every painting in the CSV, `description: null` where there is none | data-v3, later |

`manifest.json` is written last, so a run that stops midway never looks finished; it records the counts per source and the description version used.

| | |
| --- | --- |
| Reads | the newest snapshot in `data/raw/aic/` (or `data/raw/fixture/`); with WikiArt: `data/raw/wikiart/imagesinfo.csv` + `images/`, `data/descriptions/<DESC_VERSION>/wikiart.jsonl` |
| Writes | `data/processed/<v>/artworks.parquet`, `images/<id>.jpg` and `images/wikiart-<id>.jpg`, `manifest.json` (counts, catalog sha256, git commit, snapshot used) |
| Skips when | `manifest.json` exists |
| Settings | `DATA_VERSION`, `INGEST_MODE`, `DOWNLOAD_IMAGES`, `WIKIART_SOURCE`, `DESC_VERSION` |

## Run it

Needs a raw snapshot from ingest (`data/raw/aic/` or `data/raw/fixture/`). It skips if the version's `manifest.json` already exists.

```bash
DATA_VERSION=fixture INGEST_MODE=fixture DOWNLOAD_IMAGES=1 docker compose up --build --no-deps preprocess
# data-v2: the data-v1 AIC snapshot and images are reused (no new ingest), plus the described WikiArt paintings
DATA_VERSION=data-v2 INGEST_MODE=aic DOWNLOAD_IMAGES=1 WIKIART_SOURCE=described docker compose up --build --no-deps preprocess
make test-preprocess                                                   # this service's tests
```

`src/build_fixture.py` regenerates `fixtures/artworks_sample.jsonl` from AIC through the same mapping:
`cd services/preprocess && uv run --env-file ../../.env python -m src.build_fixture`.
