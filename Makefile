GIT_COMMIT := $(shell git rev-parse --short HEAD 2>/dev/null || echo unknown)
export GIT_COMMIT

.PHONY: run api down pull-data push-data data-status pipeline rebuild fixture rag-example logs clean lock tag tag-batch tag-eval eda viewer

# ---- Run the app (on data already pulled or built) ------------------------------------------------------------

## make run: the whole pipeline in order, then the API (:8000) and the web page (:3000). Steps whose output already
## exists for DATA_VERSION skip themselves, so after `make pull-data` only what isn't in DVC gets built.
run:
	docker compose up --build

## make api: just ChromaDB, the API and the web page; no pipeline step runs
api:
	docker compose up --build --no-deps chromadb api frontend

down:
	docker compose down

# ---- Data versioning (DVC + the GCS bucket) ---------------------------------------------------------------------

## make pull-data: download what the committed .dvc files point to (the data, plus any index already pushed)
pull-data:
	docker compose run --rm --build data-versioning pull

## make push-data: version DATA_VERSION (raw snapshot, catalog + images, built indexes) and upload it.
## It prints the git commands to run next (commit the .dvc pointer files).
push-data:
	docker compose run --rm --build data-versioning push

## make data-status: compare local data with the bucket
data-status:
	docker compose run --rm --build data-versioning status

# ---- Build data and indexes -------------------------------------------------------------------------------------

## make pipeline: the pipeline steps only, then stop. Builds a new version from AIC, e.g.
##   DATA_VERSION=data-v2 INGEST_MODE=aic DOWNLOAD_IMAGES=1 make pipeline   (then make push-data)
pipeline:
	docker compose up --build ingest preprocess index-images index-text

## make rebuild: rebuild both indexes for DATA_VERSION even if they exist (after changing index code).
## Data versions themselves are frozen: new data means a new DATA_VERSION, never an overwrite.
rebuild:
	docker compose up -d chromadb
	FORCE_REBUILD=1 docker compose up --build --no-deps index-images index-text

## make fixture: everything on the committed 50-painting sample, as its own version "fixture" (never data-v1).
## For quick tests, or without bucket access. Downloads its 50 images on the first run.
fixture:
	DATA_VERSION=fixture INGEST_MODE=fixture DOWNLOAD_IMAGES=1 docker compose up --build

# ---- LLM tags, EDA and the viewer (Alex) -----------------------------------------------------------------------

## Tagging costs API credits and is run by Alex only; teammates get the tags with make pull-data.
## make tag SOURCE=aic|wikiart [PROMPT=tags-v2c] [ARGS="--limit 200"]: Claude Haiku tags into data/tags/<prompt>/.
## Needs ANTHROPIC_API_KEY in .env. PROMPT is a file in services/tag/prompts/
SOURCE ?= aic
PROMPT ?= tags-v2c
tag:
	docker compose run --rm --build tag --source $(SOURCE) --prompt $(PROMPT) $(ARGS)

## make tag-batch SOURCE=aic|wikiart PROMPT=tags-v2c: the same through the Message Batches API (half price, results
## within 24 h). Run it again to check on the batches and collect the results; once collected, again resubmits
## anything still untagged. ARGS=--wait keeps checking every minute instead.
tag-batch:
	docker compose run --rm --build tag --source $(SOURCE) --prompt $(PROMPT) --batch $(ARGS)

## make tag-eval PROMPT=tags-v2c [RUNS=2]: score a prompt on the 40-painting eval set (a few cents per run) against
## tags-v1, into reports/ms2/tagging-eval/summary.md (runs saved under data/tag_eval/). ARGS="--report-only" rebuilds
## the reports from saved runs
RUNS ?= 2
tag-eval:
	docker compose run --rm --build --entrypoint "uv run --frozen --no-sync python -m src.evaluate" tag --prompt $(PROMPT) --runs $(RUNS) $(ARGS)

## make eda: profile the raw AIC records and the WikiArt CSV (columns, empty values, frequencies, text, images,
## overlap, raw -> catalog audit) into reports/ms2/eda/eda-<DATA_VERSION>.html, in the explore container
eda:
	docker compose run --rm --build explore python -m eda.eda

## make viewer [TAGS=tags-v1 | TAGS=eval/tags-v2c/run-1]: paintings with their LLM tags, tag versions side by side
## and the EDA report at http://localhost:8765/services/preprocess/viewer/ (VIEWER_PORT in .env changes 8765).
## Reads data/ on this machine: make pull-data first. TAGS empty = the newest full run in data/tags/
TAGS ?=
viewer:
	docker compose run --rm --build --service-ports -e TAGS=$(TAGS) explore sh -c \
	  "python viewer/build_data.py && echo 'Open http://localhost:8765/services/preprocess/viewer/ (or your VIEWER_PORT); Ctrl-C to stop' \
	  && exec python -m http.server 8765 --directory /repo"

# ---- MS2 evidence ------------------------------------------------------------------------------------------------

## make rag-example: one retrieval flow (brief -> retrieved context) saved to examples/, run in the api container.
## More examples: make rag-example BRIEF="..." OUT=examples/rag_example_02.json
BRIEF ?= Rainy city streets in 19th-century Paris: people with umbrellas, wet pavements, grey skies
OUT ?= examples/rag_example_01.json
RAG_ARGS ?= --top-k 5 --date-from 1800 --date-to 1899
rag-example:
	docker compose up -d chromadb
	docker compose run --rm --build --no-deps -v $(CURDIR)/examples:/repo/examples api \
	  uv run --frozen --no-sync python -m polyhistor_search.rag_example --brief "$(BRIEF)" --out /repo/$(OUT) $(RAG_ARGS)

## make logs: save every container's logs from the last run to reports/ms2/logs/
logs:
	mkdir -p reports/ms2/logs
	docker compose logs --no-color > reports/ms2/logs/run-$$(date +%Y%m%d-%H%M).log

# ---- Housekeeping ------------------------------------------------------------------------------------------------

## make clean: stop everything and delete generated data (keeps the git-tracked .dvc pointer files)
clean:
	docker compose down -v
	git clean -fdX -- data/

## make lock: refresh every service's uv.lock after editing its pyproject.toml
lock:
	@for s in ingest preprocess index_images index_text api data_versioning; do echo "== $$s"; (cd services/$$s && uv lock); done
