GIT_COMMIT := $(shell git rev-parse --short HEAD 2>/dev/null || echo unknown)
export GIT_COMMIT

SERVICES := ingest preprocess index_text index_images api
PIPELINE := ingest preprocess index_images index_text

.PHONY: run pipeline api down clean lock local logs

## make run: build and run the whole pipeline, then serve the API on :8000
run:
	docker compose up --build

## make pipeline: data + indexes only, then stop
pipeline:
	docker compose up --build ingest preprocess index-images index-text

## make api: just the API (uses existing data, or the fixtures in mock mode)
api:
	docker compose up --build api --no-deps

down:
	docker compose down

## make clean: remove generated data (keeps fixtures)
clean:
	docker compose down -v
	rm -rf data/

## make lock: refresh every uv.lock after editing a pyproject.toml
lock:
	@for s in $(SERVICES); do echo "== $$s"; (cd services/$$s && uv lock); done

## make local: run the pipeline without Docker (quick check on the fixtures)
local:
	@for s in $(PIPELINE); do echo "== $$s"; (cd services/$$s && uv run python -m src.main) || exit 1; done
	@echo "== api: cd services/api && uv run uvicorn src.main:app --reload"

## make logs: save the last run's logs as MS2 evidence
logs:
	mkdir -p reports/ms2/logs
	docker compose logs --no-color > reports/ms2/logs/run-$$(date +%Y%m%d-%H%M).log
