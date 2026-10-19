# MS2 logs

Evidence that the pipeline runs end to end in containers, on versioned data. Files 1 to 5 were recorded on Oct 19, 2026 from a clean checkout of commit `b230439`, starting from an empty `data/` folder and an empty DVC cache. File 0 is the original build of `data-v1`.

| File | What it shows | Command |
| --- | --- | --- |
| [`1-pull-data.log`](1-pull-data.log) | **Getting the data.** DVC reads the four pointer files committed in git and downloads exactly what they point to from `gs://polyhistor-215-project-data/dvc_store`: the raw AIC pull, the catalog and its 1,851 images, and both indexes (1,881 files). | `make pull-data` |
| [`2-run-data-v1.log`](2-run-data-v1.log) | **The pipeline and four searches on the real data, `data-v1`.** Every container runs in order: ingest and preprocess skip because `data-v1` is frozen, the image index is already built, and the text index is loaded into ChromaDB from the downloaded vectors. Each search is traced step by step, from the web page to the results. | `make run`, four searches, then `make logs` |
| [`3-run-fixture.log`](3-run-fixture.log) | **The pipeline on sample data, every step doing real work.** The 50 committed paintings, run as their own version (`fixture`): ingest copies them, preprocess builds the catalog and downloads 50 images, both indexes are embedded from scratch, and the API answers three searches. | `make fixture`, three searches, then `make logs` |
| [`4-tests.log`](4-tests.log) | **The tests:** 44, each service's inside its own container, all passing. | `make test` |
| [`5-rag-example.log`](5-rag-example.log) | **One retrieval flow** from a brief to the retrieved context, which it saves as [`examples/rag_example_01.json`](../../../examples/rag_example_01.json). It runs text search, image search and the combined search separately so the example file can record each one, which is why the steps appear twice. | `make rag-example` |
| [`0-original-aic-pull-2026-10-14.log`](0-original-aic-pull-2026-10-14.log) | **How `data-v1` was built** (Alex, Oct 14): ingest paging through the AIC search API, preprocess downloading the images (AIC refuses 23 of them, retried three times each), and the final 1,874-painting catalog. Recorded before the logs were made readable, so it is one JSON object per line. | `INGEST_MODE=aic DOWNLOAD_IMAGES=1 make pipeline` |

## How these files were made

**Every file is the unedited output of the command in its row.** Nothing was filtered, reformatted or edited afterwards.

- Files 1, 4 and 5 are the command's standard output, saved directly: `make pull-data > 1-pull-data.log`. Docker's own status messages ("Image built", "Container created") go to the terminal's error stream and are not part of the file.
- Files 2 and 3 come from `make logs`, which asks Docker for each container's output (`docker compose logs <container>`) and writes it in pipeline order under a heading per container. It only selects and orders: every line is exactly what the container printed. It leaves out ChromaDB's and nginx's own output and adds a two-line header.
- The searches in files 2 and 3 were sent to the web page's address, `http://localhost:3000/api/search`, which is the same request the page's Search button sends. That's why they show as coming "from the web page, via nginx".
- What the containers print is set in code: [`packages/polyhistor_schema/logging.py`](../../../packages/polyhistor_schema/src/polyhistor_schema/logging.py) and the `log(...)` calls in each service. `LOG_FORMAT=json` makes every container print one JSON object per line instead, for a log system such as Cloud Logging.

## How to read a log

Each run log starts with the git commit, then has one section per container, in pipeline order. The columns are: **time** (UTC), **container** (or the part of it, such as `search-text`), the **data version** it used, the **event**, and what happened. Indented lines continue the line above.

A search, from file 2:

```
20:12:11  api           data-v1   REQUEST   POST /search from the web page, via nginx (request 3937b0)
                                            brief "rainy Paris streets in the 19th century" · mode combined · top 5, years 1800–1899
20:12:11  search-images data-v1   EMBED     brief -> CLIP text encoder -> 512 numbers (124 ms)
20:12:11  search-images data-v1   FAISS     30 nearest images among 770 paintings with a known start year in range (1 ms)
20:12:11  search-text   data-v1   EMBED     query instruction + brief -> BAAI/bge-base-en-v1.5 -> 768 numbers (111 ms)
20:12:11  search-text   data-v1   CHROMA    90 nearest chunks in artworks-data-v1 with start year 1800–1899 -> best chunk of 30 paintings (89 ms)
20:12:11  search        data-v1   MERGE     reciprocal rank fusion of 30 image + 30 text results -> 52 paintings, 8 found by both; top 5 kept
20:12:11  api           data-v1   SEARCH    request 3937b0 -> 5 results in 330 ms
```

| Event | Meaning |
| --- | --- |
| `START` | A step begins: what it reads, its settings, and what it writes |
| `SKIPPED` | Its output already exists for this data version, so it did nothing (and says which file proves it) |
| `CHECK`, `RESTORED` | The text index found ChromaDB empty and loaded the saved vectors instead of re-embedding |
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
| `DVC` | A data-versioning step (file 1) |

## Which data version each container used

Every log line carries the data version in its third column: `data-v1` in files 1, 2 and 5, `fixture` in file 3. The exact contents of each version are pinned by the `.dvc` pointer files in `data/` and the commit tagged `data-v1` in git. Each step's details file records the version too:

- `data/processed/<version>/manifest.json`: record counts, the catalog's checksum, the raw snapshot it came from, and the git commit that built it
- `data/indexes/<version>/images/index_meta.json` and `.../text/index_meta.json`: models and their pinned revisions, settings, counts

## The sample input and output

- **Inputs:** the briefs in the `REQUEST` lines of files 2 and 3, and the brief in file 5.
- **Outputs:** the top paintings under each `SEARCH` line, and the full retrieval flow (the query as embedded, the top text chunks and image matches with scores, the merged ranking, and the context assembled for an LLM) in [`examples/rag_example_01.json`](../../../examples/rag_example_01.json).

## Making these logs again

```bash
make clean && rm -rf .dvc/cache
make pull-data > reports/ms2/logs/1-pull-data.log
make run                                   # then run a few searches on http://localhost:3000, and in another terminal:
make logs LOG=2-run-data-v1.log
make rag-example > reports/ms2/logs/5-rag-example.log
make down && make fixture                  # then a few searches, then:
make logs LOG=3-run-fixture.log
make test > reports/ms2/logs/4-tests.log
```
