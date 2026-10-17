GIT_COMMIT := $(shell git rev-parse --short HEAD 2>/dev/null || echo unknown)
export GIT_COMMIT

SERVICES := ingest preprocess index_text index_images api
PIPELINE := ingest preprocess index_images index_text

.PHONY: run pipeline rebuild api fixture fixture-local rag-example check-data pull-data push-data data-status down clean lock local logs

# Which data a run uses. Default: the real, DVC-versioned DATA_VERSION (data-v1), downloaded with make pull-data.
# Backup: the committed 50-painting fixture, built as its own version "fixture" so it never mixes with data-v1
# (quick tests, or anyone without bucket access, e.g. graders).
FIXTURE := DATA_VERSION=fixture INGEST_MODE=fixture DOWNLOAD_IMAGES=1

## make run: build data + indexes if missing (steps already built for DATA_VERSION skip), then serve the API on :8000
run: check-data
	docker compose up --build

## make pipeline: data + indexes only, then stop (also skips what's already built)
pipeline: check-data
	docker compose up --build ingest preprocess index-images index-text

## make rebuild: rebuild both indexes for DATA_VERSION even if they exist (after changing index code). The data itself
## is frozen: a new AIC pull is a new version (DATA_VERSION=data-v2 INGEST_MODE=aic DOWNLOAD_IMAGES=1 make pipeline)
rebuild: check-data
	docker compose up -d chromadb
	FORCE_REBUILD=1 docker compose up --build --no-deps index-images index-text

## make api: just ChromaDB, the API (:8000) and the web page (:3000), skipping the pipeline (on data already built or pulled)
api: check-data
	docker compose up --build --no-deps chromadb api frontend

## make fixture: everything on the 50-painting fixture as DATA_VERSION=fixture (downloads its 50 images on the first
## run). For quick tests or without bucket access; it never touches data-v1. API on :8000 as usual.
fixture:
	$(FIXTURE) docker compose up --build

## make fixture-local: the same without Docker (index-text still needs a Chroma server: see the README)
fixture-local:
	@$(FIXTURE) $(MAKE) --no-print-directory local

## make rag-example: one end-to-end retrieval flow (brief -> retrieved context) saved as JSON in examples/, run in the
## api container against the built indexes (MS2 evidence). Override BRIEF, OUT or RAG_ARGS for more examples.
BRIEF ?= Rainy city streets in 19th-century Paris: people with umbrellas, wet pavements, grey skies
OUT ?= examples/rag_example_01.json
RAG_ARGS ?= --top-k 5 --date-from 1800 --date-to 1899
rag-example: check-data
	docker compose up -d chromadb
	docker compose run --rm --build --no-deps -v $(CURDIR)/examples:/repo/examples api \
	  uv run --frozen --no-sync python -m polyhistor_search.rag_example --brief "$(BRIEF)" --out /repo/$(OUT) $(RAG_ARGS)

## check-data: stop before building DATA_VERSION out of the fixture (a fake data-v1). Passes when the version is
## on disk, when it is the fixture, or when you are building it from AIC on purpose (INGEST_MODE=aic).
check-data:
	@v="$${DATA_VERSION:-$$(sed -n 's/^DATA_VERSION=//p' .env 2>/dev/null | tail -1)}"; v="$${v:-data-v1}"; \
	m="$${INGEST_MODE:-$$(sed -n 's/^INGEST_MODE=//p' .env 2>/dev/null | tail -1)}"; m="$${m:-fixture}"; \
	if [ "$$v" != fixture ] && [ "$$m" != aic ] && [ ! -f "$${DATA_DIR:-data}/processed/$$v/manifest.json" ]; then \
	  echo "$$v is not on this machine yet."; \
	  echo "  Get it:                          make pull-data   (needs bucket access, see the README)"; \
	  echo "  No access, or just a quick test: make fixture     (the 50-painting sample, kept separate as DATA_VERSION=fixture)"; \
	  exit 1; \
	fi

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

down:
	docker compose down

## make clean: remove generated data (keeps fixtures and the git-tracked DVC pointer files under data/)
clean:
	docker compose down -v
	git clean -fdX -- data/

## make lock: refresh every uv.lock after editing a pyproject.toml
lock:
	@for s in $(SERVICES); do echo "== $$s"; (cd services/$$s && uv lock); done

## make local: run the pipeline without Docker; reads .env like compose does
## (values in your shell win over .env, e.g. INGEST_MODE=aic make local). On the fixture: make fixture-local
ENV_FILE := $(if $(wildcard .env),--env-file ../../.env)
local: check-data
	@for s in $(PIPELINE); do echo "== $$s"; (cd services/$$s && uv run $(ENV_FILE) python -m src.main) || exit 1; done
	@echo "== api: cd services/api && uv run --env-file ../../.env uvicorn src.main:app --reload"

## make logs: save the last run's logs as MS2 evidence
logs:
	mkdir -p reports/ms2/logs
	docker compose logs --no-color > reports/ms2/logs/run-$$(date +%Y%m%d-%H%M).log
