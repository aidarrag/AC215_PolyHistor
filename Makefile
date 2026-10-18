GIT_COMMIT := $(shell git rev-parse --short HEAD 2>/dev/null || echo unknown)
export GIT_COMMIT

SERVICES := ingest preprocess index_text index_images api
PIPELINE := ingest preprocess index_images index_text

.PHONY: run pipeline rebuild api pull-data push-data data-status tag tag-batch tag-eval viewer eda down clean lock local logs

## make run: build data + indexes if missing (steps already built for DATA_VERSION skip), then serve the API on :8000
run:
	docker compose up --build

## make pipeline: data + indexes only, then stop (also skips what's already built)
pipeline:
	docker compose up --build ingest preprocess index-images index-text

## make rebuild: redo every pipeline step for DATA_VERSION even if it exists (overwrites that version)
rebuild:
	FORCE_REBUILD=1 docker compose up --build ingest preprocess index-images index-text

## make api: just the API + ChromaDB, skipping the pipeline (uses existing data, or the fixtures in mock mode)
api:
	docker compose up --build --no-deps chromadb api

## make push-data: version DATA_VERSION with DVC and upload it to the GCS bucket (raw snapshot, catalog + images,
## and any index whose owner has built the real thing). It prints the git commands to run next.
push-data:
	docker compose run --rm --build data-versioning push

## make pull-data: download the versioned data the committed .dvc files point to, instead of rebuilding it
pull-data:
	docker compose run --rm --build data-versioning pull

## make data-status: compare local data with what is in the bucket
data-status:
	docker compose run --rm --build data-versioning status

## Tagging targets are for Alex (they cost API credits); teammates get the tags with make pull-data.
## make tag SOURCE=aic|wikiart [PROMPT=tags-v2c] [ARGS="--limit 200"]: LLM tags (Claude Haiku) into data/tags/;
## needs ANTHROPIC_API_KEY in .env. PROMPT is a file in services/tag/prompts/
SOURCE ?= aic
PROMPT ?= tags-v2c
tag:
	docker compose run --rm --build tag --source $(SOURCE) --prompt $(PROMPT) $(ARGS)

## make tag-batch SOURCE=aic|wikiart PROMPT=tags-v2c: the same tagging through the Message Batches API (half price,
## results within 24 h). Run the same command again to check on it and collect the results; once collected, running
## it again resubmits anything still untagged. ARGS=--wait keeps checking every minute instead.
tag-batch:
	docker compose run --rm --build tag --source $(SOURCE) --prompt $(PROMPT) --batch $(ARGS)

## make tag-eval PROMPT=tags-v2c [RUNS=2]: test a prompt on the 40-painting eval set (a few cents per run) and
## compare it with tags-v1 in reports/ms2/tagging-eval/summary.md (runs saved in data/tag_eval/).
## ARGS="--report-only" just rebuilds the reports
RUNS ?= 2
tag-eval:
	docker compose run --rm --build --entrypoint "uv run --frozen --no-sync python -m src.evaluate" tag --prompt $(PROMPT) --runs $(RUNS) $(ARGS)

## make eda: profile the raw AIC records and the WikiArt CSV (columns, empty values, frequencies, text, images,
## overlap, raw -> catalog audit) into reports/ms2/eda/eda-<DATA_VERSION>.html
eda:
	docker compose run --rm --build explore python -m eda.eda

## make viewer [TAGS=tags-v1 | TAGS=eval/tags-v2c/run-1]: paintings, LLM tags, tag versions and the EDA report at
## http://localhost:8765/services/preprocess/viewer/ (VIEWER_PORT in .env changes 8765). Reads data/ on your
## machine: teammates run make pull-data first. TAGS empty = the newest full run in data/tags/ (e.g. tags-v2c)
TAGS ?=
viewer:
	docker compose run --rm --build --service-ports -e TAGS=$(TAGS) explore sh -c \
	  "python viewer/build_data.py && echo 'Open http://localhost:8765/services/preprocess/viewer/ (or your VIEWER_PORT); Ctrl-C to stop' \
	  && exec python -m http.server 8765 --directory /repo"

down:
	docker compose down

## make clean: remove generated data (keeps fixtures)
clean:
	docker compose down -v
	rm -rf data/

## make lock: refresh every uv.lock after editing a pyproject.toml
lock:
	@for s in $(SERVICES); do echo "== $$s"; (cd services/$$s && uv lock); done

## make local: run the pipeline without Docker (quick check on the fixtures); reads .env like compose does
## (values in your shell win over .env, e.g. INGEST_MODE=aic make local)
ENV_FILE := $(if $(wildcard .env),--env-file ../../.env)
local:
	@for s in $(PIPELINE); do echo "== $$s"; (cd services/$$s && uv run $(ENV_FILE) python -m src.main) || exit 1; done
	@echo "== api: cd services/api && uv run --env-file ../../.env uvicorn src.main:app --reload"

## make logs: save the last run's logs as MS2 evidence
logs:
	mkdir -p reports/ms2/logs
	docker compose logs --no-color > reports/ms2/logs/run-$$(date +%Y%m%d-%H%M).log
