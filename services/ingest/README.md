# ingest

Pulls the raw records a data version is built from. Owner: Alex.

- `INGEST_MODE=aic`: queries the AIC search API for public-domain paintings with an image. AIC refuses anonymous paging past 1,000 results, so every request asks for "ids after the last one saved" (keyset pagination). Each response is saved as it arrives, so an interrupted pull resumes (`SNAPSHOT_DATE`); failed requests retry with exponential backoff; requests are spaced about a second apart.
- `INGEST_MODE=fixture`: copies the 50 committed paintings in `fixtures/artworks_sample.jsonl`. Only allowed for `DATA_VERSION=fixture`.

| | |
| --- | --- |
| Reads | AIC search API, or the fixture |
| Writes | `data/raw/aic/<snapshot-date>/records.jsonl` (`data/raw/fixture/...` for the fixture) |
| Skips when | `data/processed/<DATA_VERSION>/manifest.json` exists (the version is already built) |
| Settings | `DATA_VERSION`, `INGEST_MODE`, `MAX_RECORDS`, `SNAPSHOT_DATE`, `AIC_USER_AGENT` |

```bash
DATA_VERSION=data-v2 INGEST_MODE=aic docker compose up --build --no-deps ingest   # this step alone
make test                                                                          # tests/ (no network)
```

Code: `src/main.py`. Dependencies: `pyproject.toml` + `uv.lock`.
