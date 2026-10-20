# MS2 logs

Evidence that the pipeline runs end to end in containers, on versioned data, with one command. Files 1 to 4 were recorded on Oct 20, 2026 at commit `7c5c410`, starting from an empty `data/` folder and an empty DVC cache (a fresh clone). File 0 is the original build of `data-v1`.

| File | What it shows | Command |
| --- | --- | --- |
| [`0-original-aic-pull-2026-10-14.log`](0-original-aic-pull-2026-10-14.log) | **How `data-v1` was built** (Alex, Oct 14): ingest paging through the AIC search API, then preprocess building the catalog and downloading the images (AIC refuses 23 of them, retried three times each), ending with the 1,874-painting catalog. Recorded before the logs were made readable, so it is one JSON object per line. Afterwards the data was pushed to the bucket with `make push-data`; the `.dvc` pointer files and the `data-v1` git tag are the record of that push. | `INGEST_MODE=aic DOWNLOAD_IMAGES=1 make pipeline` |
| [`1-make-run.log`](1-make-run.log) | **The one command, from a fresh clone.** `make run` first pulls `data-v1` from the bucket (1,881 files: the raw pull, the catalog and images, both indexes), then runs every container in order: ingest and preprocess skip because `data-v1` is built, the image index is already built, and the text index is loaded into ChromaDB from the pulled vectors. The API starts and answers four searches, each traced step by step from the web page to the results. | `make run` (searches sent while it ran, then `make down`) |
| [`2-run-fixture.log`](2-run-fixture.log) | **The pipeline on sample data, every step doing real work.** The 50 committed paintings, run as their own version (`fixture`): ingest copies them, preprocess builds the catalog and downloads 50 images, both indexes are embedded from scratch, and the API answers three searches. | `make fixture`, three searches, then `make logs` |
| [`3-tests.log`](3-tests.log) | **The tests:** 44, each service's inside its own container, all passing. | `make test` |
| [`4-rag-example.log`](4-rag-example.log) | **One retrieval flow** from a brief to the retrieved context, saved as [`examples/rag_example_01.json`](../../../examples/rag_example_01.json). It runs text search, image search and the combined search separately so the example file can record each one, which is why the steps appear twice. | `make rag-example` |

## How these files were made

**Every file is the unedited output of the command in its row.** Nothing was filtered, reformatted or edited afterwards.

- Files 1, 3 and 4 are the command's standard output, saved directly (`make run > 1-make-run.log`). Docker's own status messages ("Image built", "Container created") go to the terminal's error stream and are not part of the files.
- In file 1, Docker Compose writes an invisible terminal code before each "exited with code" line (it always does); in some viewers it shows as `[K`. The last line, `api-1 exited with code 143`, is the API being stopped by `make down` at the end of the recording.
- File 2 comes from `make logs`, which asks Docker for each container's output (`docker compose logs <container>`) and writes it in pipeline order under a heading per container. It only selects and orders: every line is exactly what the container printed.
- The searches were sent to the web page's address, `http://localhost:3000/api/search`, the same request the page's Search button sends, so they show as coming "from the web page, via nginx".
- What the containers print is set in code: [`packages/polyhistor_schema/logging.py`](../../../packages/polyhistor_schema/src/polyhistor_schema/logging.py) and the `log(...)` calls in each service. `LOG_FORMAT=json` makes every container print one JSON object per line instead, for a log system such as Cloud Logging.

## How to read a log

The columns are: **time** (UTC), **container** (or the part of it, such as `search-text`), the **data version** it used, the **event**, and what happened. Indented lines continue the line above. In file 1 each line also starts with the container's name (`api-1  |`), because `make run` shows every container's output as it happens.

A search, from file 1:

```
REQUEST   POST /search from the web page, via nginx (request 75d4fb)
          brief "rainy Paris streets in the 19th century" · mode combined · top 5, years 1800–1899
EMBED     brief -> CLIP text encoder -> 512 numbers
FAISS     30 nearest images among 770 paintings with a known start year in range
EMBED     query instruction + brief -> BAAI/bge-base-en-v1.5 -> 768 numbers
CHROMA    90 nearest chunks in artworks-data-v1 with start year 1800–1899 -> best chunk of 30 paintings
MERGE     reciprocal rank fusion of 30 image + 30 text results -> 52 paintings, 8 found by both; top 5 kept
SEARCH    request 75d4fb -> 5 results
```

| Event | Meaning |
| --- | --- |
| `DVC` | Getting the data: which pointer files git holds, what was downloaded, what is now on disk |
| `START` | A step begins: what it reads, its settings, and what it writes |
| `SKIPPED` | Its output already exists for this data version, so it did nothing (and says which file proves it) |
| `CHECK`, `RESTORED` | The text index found ChromaDB empty and loaded the pulled vectors instead of re-embedding |
| `CATALOG`, `IMAGES`, `EMBEDDING` | Progress of a step doing real work |
| `DONE`, `BUILT` | The step finished: what it produced, counts, how long it took, and where the details are |
| `LOADED`, `READY` | The API loaded both indexes and is serving |
| `REQUEST` | A search arrived: from where, its request id, and what was asked |
| `EMBED` | The brief turned into numbers: by CLIP for image search; by bge, with its query instruction, for text search |
| `FAISS` | Image search: the nearest paintings by image, among those passing the year filter, with the best scores |
| `CHROMA` | Text search: the nearest text chunks, reduced to each painting's best chunk, with the best scores |
| `MERGE` | The two lists combined with reciprocal rank fusion; "found by both" are the paintings the two searches agreed on |
| `SEARCH` | The answer for that request id: result count, total time, and the top three paintings |
| `FAILED`, `REBUILD`, `NO IMAGE`, `RETRY`, `WAITING` | Something went wrong or was worked around, and what the step did about it |

## Which data version each container used

Every log line carries the data version in its third column: `data-v1` in files 1 and 4, `fixture` in file 2. The exact contents of each version are pinned by the `.dvc` pointer files in `data/` and the commit tagged `data-v1` in git; `make run` pulls first, so `data/` always matches them. Each step's details file records the version too:

- `data/processed/<version>/manifest.json`: record counts, the catalog's checksum, the raw snapshot it came from, and the git commit that built it
- `data/indexes/<version>/images/index_meta.json` and `.../text/index_meta.json`: models and their pinned revisions, settings, counts

## The sample input and output

- **Inputs:** the briefs in the `REQUEST` lines of files 1 and 2, and the brief in file 4.
- **Outputs:** the top paintings under each `SEARCH` line, and the full retrieval flow (the query as embedded, the top text chunks and image matches with scores, the merged ranking, and the context assembled for an LLM) in [`examples/rag_example_01.json`](../../../examples/rag_example_01.json).

## The same logs as JSON

Every Python container can print one JSON object per line instead (for a log system such as Cloud Logging): put `LOG_FORMAT=json` in front of the command, or set it in `.env`.

```bash
LOG_FORMAT=json make run          # or make fixture, make logs, ...
```

Each line then looks like:

```json
{"ts": "2026-10-20T19:36:25+00:00", "level": "info", "step": "ingest", "dataset_version": "data-v1", "event": "SKIPPED", "message": "data-v1 is already built (data/processed/data-v1/manifest.json exists)"}
```

Lines also carry any extra fields the step records (for a search: `request_id`, `query`, `mode`, `returned`). The data-versioning tool's `DVC` lines stay readable text.

## Making these logs again

```bash
make clean && rm -rf .dvc/cache                         # a fresh clone's state
make run > reports/ms2/logs/1-make-run.log              # then search on http://localhost:3000; in another terminal:
make rag-example > reports/ms2/logs/4-rag-example.log
make down                                               # ends make run
make fixture                                            # then a few searches, then:
make logs LOG=2-run-fixture.log && make down
make test > reports/ms2/logs/3-tests.log
```
