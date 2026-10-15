GIT_COMMIT := $(shell git rev-parse --short HEAD 2>/dev/null || echo unknown)
export GIT_COMMIT

SERVICES := ingest preprocess index_text index_images api
PIPELINE := ingest preprocess index_images index_text

.PHONY: run pipeline rebuild api pull-data push-data data-status down clean lock local logs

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
