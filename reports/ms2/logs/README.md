# MS2 logs

Evidence that the pipeline runs end to end in containers, on versioned data. Files 1 to 4 were recorded on Oct 19, 2026 from a clean checkout of commit `f86b20e`; file 0 is the original build of `data-v1`.

| File | What it shows | Made with |
| --- | --- | --- |
| [`1-pull-data.log`](1-pull-data.log) | **Getting the data.** DVC reads the four pointer files committed in git and downloads exactly what they point to from `gs://polyhistor-215-project-data/dvc_store`: the raw AIC pull, the catalog and its 1,851 images, and both indexes (1,881 files, 35 seconds). | `make pull-data` |
| [`2-run-data-v1.log`](2-run-data-v1.log) | **The pipeline on the real data, `data-v1`.** Every container runs in order. Ingest and preprocess skip because `data-v1` is frozen; the image index is already built; the text index is loaded into ChromaDB from the downloaded vectors in 4 seconds. The API then answers four sample searches, and the last section is the retrieval example. | `make run`, four searches, `make logs`, `make rag-example` |
| [`3-run-fixture.log`](3-run-fixture.log) | **The pipeline on sample data, every step doing real work.** The 50 committed paintings, run as their own version (`fixture`): ingest copies them, preprocess builds the catalog and downloads 50 images, both indexes are embedded from scratch, and the API answers three searches. | `make fixture`, three searches, `make logs` |
| [`4-tests.log`](4-tests.log) | **The tests:** 44, each service's inside its own container, all passing. | `make test` |
| [`0-original-aic-pull-2026-10-14.log`](0-original-aic-pull-2026-10-14.log) | **How `data-v1` was built** (Alex, Oct 14): ingest paging through the AIC search API, preprocess downloading the images (AIC refuses 23 of them, retried three times each), and the final 1,874-painting catalog. Recorded before the logs were made readable, so it is one JSON object per line. | `INGEST_MODE=aic DOWNLOAD_IMAGES=1 make pipeline` |

## How to read a log

Each run log starts with the git commit, then has one section per container, in pipeline order:

```
=== index-text ============================================================
18:59:59  index-text    data-v1   START     collection artworks-data-v1, model BAAI/bge-base-en-v1.5, ...
18:59:59  index-text    data-v1   CHECK     ChromaDB has no collection artworks-data-v1 yet
19:00:03  index-text    data-v1   RESTORED  1,954 chunks loaded into ChromaDB collection artworks-data-v1 in 4.0 s ...
```

The columns are: **time** (UTC), **container**, **data version** the container used, **event**, and what happened. Indented lines continue the line above.

| Event | Meaning |
| --- | --- |
| `START` | The step begins: what it reads, its settings, and what it writes |
| `SKIPPED` | Its output already exists for this data version, so it did nothing (and says which file proves it) |
| `RESTORED` | The text index was loaded into ChromaDB from the saved vectors instead of being re-embedded |
| `CATALOG`, `IMAGES`, `EMBEDDING` | Progress of a step doing real work |
| `DONE`, `BUILT` | The step finished: what it produced, counts, how long it took, and where the details are |
| `LOADED`, `READY` | The API loaded the indexes and is serving |
| `SEARCH` | One search: the brief, the mode and year filter, the result count and time, and the top three paintings with which search found them (`image + text` means both agreed) |
| `CHECK`, `REBUILD`, `NO IMAGE`, `RETRY`, `WAITING` | Something the step checked or worked around, and what it did about it |
| `DVC` | A data-versioning step (`1-pull-data.log`) |

## Which data version each container used

Every log line carries the data version in its third column: `data-v1` in `1-pull-data.log` and `2-run-data-v1.log`, `fixture` in `3-run-fixture.log`. The exact contents of each version are pinned by the `.dvc` pointer files in `data/`, and the commit tagged `data-v1` in git. Each step's details file records the version too:

- `data/processed/<version>/manifest.json`: record counts, the catalog's checksum, the raw snapshot it came from, and the git commit that built it
- `data/indexes/<version>/images/index_meta.json` and `.../text/index_meta.json`: models and their pinned revisions, settings, counts

## The sample input and output

- **Inputs:** the briefs in the `SEARCH` lines of files 2 and 3, and the brief in [`examples/rag_example_01.json`](../../../examples/rag_example_01.json).
- **Outputs:** the top paintings listed under each `SEARCH` line; the full retrieval flow (the query as embedded, the top text chunks and image matches with scores, the merged ranking, and the context assembled for an LLM) in the example file.

## Making these logs again

```bash
make clean && make pull-data          # 1: fresh data from the bucket
make run                              # 2: in another terminal, run a few searches on http://localhost:3000
make logs LOG=2-run-data-v1.log
make down && make fixture             # 3: then searches, then: make logs LOG=3-run-fixture.log
make test                             # 4
```

The logs come from the code in `packages/polyhistor_schema/logging.py`. `LOG_FORMAT=json` switches every container to one JSON object per line, for a log system such as Cloud Logging.
