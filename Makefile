# Git for Windows rewrites "/repo/..." in docker -v arguments; this turns that off (no effect on macOS/Linux)
export MSYS_NO_PATHCONV=1

GIT_COMMIT := $(shell git rev-parse --short HEAD 2>/dev/null || echo unknown)
export GIT_COMMIT

.PHONY: run api ensure-data down pull-data push-data data-status pipeline rebuild fixture rag-example logs test clean lock \
	test-ingest test-preprocess test-index-images test-index-text test-api

# ---- Run the app ---------------------------------------------------------------------------------------------

## make run: one command from a fresh clone. If DATA_VERSION is versioned in DVC but not on this machine yet, it is
## downloaded first (make pull-data). Then the whole pipeline runs in order (steps whose output exists skip themselves)
## and the API (:8000) and web page (:3000) start.
run: ensure-data
	docker compose up --build

## make api: just ChromaDB, the API and the web page (no pipeline step), downloading the data first if needed
api: ensure-data
	docker compose up --build --no-deps chromadb api frontend

## ensure-data: download DATA_VERSION with DVC when its pointer files are committed but its data isn't on disk.
## A version without pointers (the fixture, or one being built from AIC) is left to the pipeline.
ensure-data:
	@v="$${DATA_VERSION:-$$(sed -n 's/^DATA_VERSION=//p' .env 2>/dev/null | tail -1)}"; v="$${v:-data-v1}"; \
	missing=""; \
	[ -f data/processed/$$v.dvc ] && [ ! -f data/processed/$$v/manifest.json ] && missing="$$missing catalog"; \
	[ -f data/indexes/$$v/images.dvc ] && [ ! -f data/indexes/$$v/images/index_meta.json ] && missing="$$missing image-index"; \
	[ -f data/indexes/$$v/text.dvc ] && [ ! -f data/indexes/$$v/text/index_meta.json ] && missing="$$missing text-index"; \
	if [ -n "$$missing" ]; then \
	  echo "$$v is versioned in DVC but not on this machine (missing:$$missing): downloading it first"; \
	  $(MAKE) --no-print-directory pull-data || { \
	    echo "Could not download $$v from the bucket. Log in once with: gcloud auth application-default login"; \
	    echo "(needs read access to the bucket), or run the 50-painting sample instead: make fixture"; exit 1; }; \
	fi

down:
	docker compose down

# ---- Data versioning (DVC + the GCS bucket) ---------------------------------------------------------------------

## make pull-data: download what the committed .dvc files point to (the data, plus any index already pushed)
pull-data:
	@docker compose --profile tools build --quiet data-versioning
	docker compose run --rm data-versioning pull

## make push-data: version DATA_VERSION (raw snapshot, catalog + images, built indexes) and upload it.
## It prints the git commands to run next (commit the .dvc pointer files).
push-data:
	@docker compose --profile tools build --quiet data-versioning
	docker compose run --rm data-versioning push

## make data-status: compare local data with the bucket
data-status:
	@docker compose --profile tools build --quiet data-versioning
	docker compose run --rm data-versioning status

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

# ---- MS2 evidence ------------------------------------------------------------------------------------------------

## make rag-example: one retrieval flow (brief -> retrieved context) saved to examples/, run in the api container.
## More examples: make rag-example BRIEF="..." OUT=examples/rag_example_02.json
BRIEF ?= Rainy city streets in 19th-century Paris: people with umbrellas, wet pavements, grey skies
OUT ?= examples/rag_example_01.json
RAG_ARGS ?= --top-k 5 --date-from 1800 --date-to 1899
rag-example:
	docker compose up -d chromadb
	@docker compose build --quiet api
	docker compose run --rm --no-deps -v ./examples:/repo/examples api \
	  uv run --frozen --no-sync python -m polyhistor_search.rag_example --brief "$(BRIEF)" --out /repo/$(OUT) $(RAG_ARGS)

## make logs: save the last run's logs to reports/ms2/logs/, one section per container in pipeline order
## (ChromaDB's and nginx's own output left out). It only selects and orders: each line is exactly what the container
## printed. Name the file: make logs LOG=2-run-data-v1.log
LOG ?= run-$(shell date +%Y%m%d-%H%M).log
logs:
	@mkdir -p reports/ms2/logs
	@{ echo "PolyHistor run log · saved $$(date -u '+%Y-%m-%d %H:%M UTC') · git $(GIT_COMMIT)"; \
	   echo "Columns: time (UTC) · container · data version · event · what happened"; \
	   for s in ingest preprocess index-images index-text api; do \
	     printf '\n=== %s %s\n' "$$s" "$$(printf '=%.0s' $$(seq 1 $$((70 - $${#s}))))"; \
	     docker compose logs --no-color --no-log-prefix $$s 2>/dev/null || echo "(not run)"; \
	   done; } > reports/ms2/logs/$(LOG)
	@echo "saved reports/ms2/logs/$(LOG)"

# ---- Tests ---------------------------------------------------------------------------------------------------

## make test: every service's tests, each inside its own container. make test-<service> runs one (e.g. make test-api).
## Tests are mounted at run time (not baked into the images) and pytest is added on the fly, so images and lockfiles
## stay as they are. They never touch data/.
PYTEST = uv run --frozen --no-sync --with "pytest>=8,<9" python -m pytest -v --no-header -p no:cacheprovider
TEST_RUN = docker compose run --rm --no-deps
test: test-ingest test-preprocess test-index-images test-index-text test-api

test-ingest:
	@docker compose build --quiet ingest
	@echo "=== ingest ==="
	@$(TEST_RUN) -v ./services/ingest/tests:/repo/services/ingest/tests ingest $(PYTEST) tests

test-preprocess:
	@docker compose build --quiet preprocess
	@echo; echo "=== preprocess ==="
	@$(TEST_RUN) -v ./services/preprocess/tests:/repo/services/preprocess/tests preprocess $(PYTEST) tests

test-index-images:
	@docker compose build --quiet index-images
	@echo; echo "=== index-images ==="
	@$(TEST_RUN) -v ./services/index_images/tests:/repo/services/index_images/tests index-images $(PYTEST) tests

test-index-text:
	@docker compose build --quiet index-text
	@echo; echo "=== index-text ==="
	@$(TEST_RUN) -v ./services/index_text/tests:/repo/services/index_text/tests index-text $(PYTEST) tests

test-api:
	@docker compose build --quiet api
	@echo; echo "=== api, and the shared packages (packages/polyhistor_schema, packages/polyhistor_search) ==="
	@$(TEST_RUN) -v ./services/api/tests:/repo/services/api/tests \
	  -v ./packages/polyhistor_schema/tests:/repo/packages/polyhistor_schema/tests \
	  -v ./packages/polyhistor_search/tests:/repo/packages/polyhistor_search/tests \
	  api $(PYTEST) tests ../../packages/polyhistor_schema/tests ../../packages/polyhistor_search/tests

# ---- Housekeeping ------------------------------------------------------------------------------------------------

## make clean: stop everything and delete generated data (keeps the git-tracked .dvc pointer files)
clean:
	docker compose down -v
	git clean -fdX -- data/

## make lock: refresh every service's uv.lock after editing its pyproject.toml
lock:
	@for s in ingest preprocess index_images index_text api data_versioning; do echo "== $$s"; (cd services/$$s && uv lock); done
