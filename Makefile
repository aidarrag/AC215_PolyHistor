GIT_COMMIT := $(shell git rev-parse --short HEAD 2>/dev/null || echo unknown)
export GIT_COMMIT

SERVICES := ingest preprocess index_text index_images api
PIPELINE := ingest preprocess index_images index_text

.PHONY: run pipeline rebuild api pull-data push-data down clean lock local logs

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

## make pull-data / push-data: share built data + indexes so new machines don't rebuild them.
## Not set up yet: Alex is choosing the tool (DVC + GCS bucket). See "Open decisions" in the README.
pull-data push-data:
	@echo "make $@ is not set up yet (owner: Alex, DVC). See 'Open decisions' in the README."; exit 1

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
ENV_FILE := $(if $(wildcard .env),--env-file $(CURDIR)/.env)
local:
	@for s in $(PIPELINE); do echo "== $$s"; (cd services/$$s && uv run $(ENV_FILE) python -m src.main) || exit 1; done
	@echo "== api: cd services/api && uv run --env-file ../../.env uvicorn src.main:app --reload"

## make logs: save the last run's logs as MS2 evidence
logs:
	mkdir -p reports/ms2/logs
	docker compose logs --no-color > reports/ms2/logs/run-$$(date +%Y%m%d-%H%M).log
