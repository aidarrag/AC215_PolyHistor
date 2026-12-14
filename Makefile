# Git for Windows rewrites "/repo/..." in docker -v arguments; this turns that off (no effect on macOS/Linux)
export MSYS_NO_PATHCONV=1

GIT_COMMIT := $(shell git rev-parse --short HEAD 2>/dev/null || echo unknown)
export GIT_COMMIT

.PHONY: run api down pull-data push-data data-status pipeline rebuild fixture rag-example logs test clean lock \
	gemini-setup agent-gemini agent-anthropic llm-status \
	test-ingest test-preprocess test-index-images test-polyhistor-clip test-index-text test-api test-agent tag tag-batch tag-eval describe describe-tidy eda viewer \
	exhibit exhibit-viewer cloud-setup release-data deploy-api test-api-live check lint format hook test-system test-tag test-data-versioning test-frontend \
	kind-up kind-deploy kind-load kind-down k8s-shell gke-setup gke-ci-setup gke-up gke-deploy gke-load gke-down
# ---- Run the app ---------------------------------------------------------------------------------------------

## make run: one command from a fresh clone. First makes data/ match the DVC pointers committed in git (make pull-data:
## downloads what's missing, restores anything edited, does nothing if it already matches), then runs the whole
## pipeline in order (steps whose output exists skip themselves) and starts the API (:8000), the agents (:8002) and
## the web page (:3000).
## Needs the gcloud login once; without bucket access use make fixture.
run: pull-data
	@docker compose build --quiet
	docker compose --ansi never up

## make api: just ChromaDB, the API, the agents' tools, the agents and the web page, on the data already on this
## machine (no pull, no pipeline)
api:
	docker compose up --build --no-deps chromadb api agent frontend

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

# ---- Cloud Run (the API as a serverless service; deploy/*.sh, settings from .env) -------------------------------

## make cloud-setup: once per GCP project, idempotent: APIs, the Artifact Registry repo, the API's runtime service
## account (reads the bucket, nothing else), your deployer roles. Needs gcloud auth login and GCP_PROJECT in .env.
cloud-setup:
	bash deploy/cloudrun-setup.sh

## make release-data: publish DATA_VERSION to the bucket as plain files (gs://<bucket>/releases/<version>/), the
## layout the deployed API mounts. Once per data version, after make pull-data.
release-data:
	bash deploy/release-data.sh

## make deploy-api: build the API image for linux/amd64, push it, deploy it to Cloud Run with the bucket mounted,
## smoke-test its URL. After every code change. WARM=1 keeps one instance up (a demo); COLD=1 lets it scale to zero.
deploy-api:
	bash deploy/cloudrun-deploy.sh $(if $(WARM),--warm,) $(if $(COLD),--cold,)

## make cloud-setup-app: once per project, after cloud-setup: Secret Manager + Compute APIs, the agents' and the page's
## runtime accounts, ANTHROPIC_API_KEY from .env into the secret (agents' account only), Private Google Access.
cloud-setup-app:
	bash deploy/cloudrun-setup-app.sh

## make deploy-agent: the agents next to the API, reachable only from the page (ingress internal), fake lenses unless
## REAL=1 (spends credits). PUBLIC=1 opens its URL for a smoke test or a demo.
deploy-agent:
	bash deploy/cloudrun-deploy-agent.sh $(if $(REAL),--real,) $(if $(PUBLIC),--public,)

## make deploy-frontend: the page (nginx, public) pointed at the two services; smoke test through it.
deploy-frontend:
	bash deploy/cloudrun-deploy-frontend.sh

## make deploy-app: api, agents, page, in order; prints the app's URL.
deploy-app: deploy-api deploy-agent deploy-frontend

## make undeploy-app: delete the three services (images, data release and the secret stay).
undeploy-app:
	bash deploy/cloudrun-undeploy.sh

# ---- Kubernetes (deploy/k8s/README.md). kind, kubectl, gcloud and Pulumi run in a tools container: the laptop needs
# ---- only Docker. First the cluster on a laptop (kind-*), then the one on Google Cloud (gke-*) -----------------------

## make kind-up: a three-node Kubernetes cluster on this laptop (kind), with metrics-server. Needs a built version
## in data/ (make pull-data), which the cluster's nodes mount read-only.
kind-up:
	deploy/k8s/shell.sh scripts/create-cluster-kind.sh

## make kind-deploy: build the api, agent and frontend images, copy them into the cluster and start the app on
## http://localhost:3100. Fake lenses (no key, no cost) unless REAL=1: then the key from .env goes into a Secret and
## each brief spends credits. Run it again after a code change.
kind-deploy:
	REAL=$(REAL) deploy/k8s/shell.sh scripts/deploy-kind.sh

## make kind-load [N=300] [P=8]: N searches through the page, P at a time, to keep the API's pods busy (no Claude
## call, no cost). Watch them in another terminal: make k8s-shell, then kubectl get pods,hpa -w
kind-load:
	deploy/k8s/shell.sh scripts/load.sh $(or $(N),300) $(or $(P),8)

## make k8s-shell: a shell with kubectl, pointed at the cluster you last created (the laptop's or GKE's) and the
## polyhistor namespace. kubectl config get-contexts lists both; kubectl config use-context <name> switches.
k8s-shell:
	deploy/k8s/shell.sh

## make kind-down: delete the laptop cluster (data/ and the images stay)
kind-down:
	deploy/k8s/shell.sh scripts/delete-cluster-kind.sh

## The gke-* targets act as you on Google Cloud: log in once with `gcloud auth application-default login`, and put
## GCP_PROJECT in .env.
## make gke-setup: once per Google Cloud project, by someone who may change its access (Owner, or Editor with Project
## IAM Admin): the APIs, the registry, the page's fixed address, and what the nodes' service account (gke-nodes) may
## do. Creates nothing that runs.
gke-setup:
	deploy/k8s/shell.sh scripts/setup-gke.sh

## make gke-ci-setup: once per project, after gke-setup, by a project owner: the github-deployer service account that
## .github/workflows/deploy-app.yml deploys as (push images, update the workloads; nothing more), and its key for the
## repository secret GOOGLE_APPLICATION_CREDENTIALS. Prints the gh commands that put it in GitHub.
gke-ci-setup:
	deploy/k8s/shell.sh scripts/setup-ci.sh

## make gke-up: the GKE cluster, with Pulumi (deploy/k8s/pulumi): a network, three e2-standard-2 nodes, the bucket
## readable by the API's pods. About 12 minutes, and about $0.25 an hour until make gke-down. After make gke-setup.
## GKE_NODES and GKE_MACHINE change the nodes.
gke-up:
	deploy/k8s/shell.sh scripts/create-cluster-gke.sh

## make gke-deploy: build the three images for linux/amd64, push them, start the app on the cluster and print its
## address. Fake lenses unless REAL=1 (the key from .env goes into a Secret; briefs spend credits). NO_BUILD=1
## deploys the images already pushed for this commit. Needs this data version in the bucket (make release-data).
gke-deploy:
	REAL=$(REAL) NO_BUILD=$(NO_BUILD) deploy/k8s/shell.sh scripts/deploy-gke.sh

## make gke-load URL=http://<the app's address> [N=300] [P=8]: the same searches as kind-load, at the GKE address
gke-load:
	@test -n "$(URL)" || { echo "Usage: make gke-load URL=http://<the app's address> (make gke-deploy prints it)"; exit 1; }
	deploy/k8s/shell.sh scripts/load.sh $(or $(N),300) $(or $(P),8) $(URL)

## make gke-down: delete the workloads, the load balancer and the cluster (about 13 minutes). The registry, the
## bucket and the address stay, so gke-up and gke-deploy bring the app back on the same address.
gke-down:
	deploy/k8s/shell.sh scripts/delete-cluster-gke.sh

## Gemini for testing the deployed agents without Anthropic credits (deploy/k8s/scripts/llm.sh; the agent side is
## services/agent/src/openai_compat.py, LLM_PROVIDER=openai). After make gke-up and a deploy.
##   make gemini-setup     once: Vertex AI on, and the agent pod's identity may call it
##   make agent-gemini     the agents call Gemini on Vertex AI, pay per token: the lenses GEMINI_MODEL (default
##                         google/gemini-3.5-flash-lite), the curator GEMINI_CURATOR_MODEL (default google/gemini-3.8-flash)
##   make agent-anthropic  back to the deploy's settings
##   make llm-status       what the agents call now
gemini-setup:
	deploy/k8s/shell.sh scripts/llm.sh gemini-setup

agent-gemini:
	GEMINI_MODEL=$(GEMINI_MODEL) GEMINI_CURATOR_MODEL=$(GEMINI_CURATOR_MODEL) deploy/k8s/shell.sh scripts/llm.sh gemini

agent-anthropic:
	deploy/k8s/shell.sh scripts/llm.sh anthropic

llm-status:
	deploy/k8s/shell.sh scripts/llm.sh status

## make test-api-live: the API's system tests against a running service (tests run in a container, so the compose
## API is http://api:8000, not localhost): API_URL=http://api:8000 make test-api-live, or API_URL=https://...run.app
test-api-live:
	@test -n "$(API_URL)" || (echo "Set API_URL, e.g. API_URL=http://api:8000 make test-api-live (compose) or the Cloud Run URL"; exit 1)
	@echo "building the api image if it isn't built yet (the first time takes several minutes)"
	@docker compose build --progress=plain api 2>&1 | grep -E '^#[0-9]+ (\[|DONE|CACHED|ERROR)' || true
	@echo; echo "=== api (live: $(API_URL)) ==="
	@$(TEST_RUN) -e API_URL=$(API_URL) -v ./services/api/tests:/repo/services/api/tests api $(PYTEST) tests/test_live.py -m system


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
## For quick tests, or without bucket access: no edits, no credentials, no key. The lenses answer from their fixture;
## `make fixture AGENT_FAKE=0` runs them for real (needs ANTHROPIC_API_KEY in .env).
fixture: AGENT_FAKE ?= 1
fixture:
	DATA_VERSION=fixture INGEST_MODE=fixture DOWNLOAD_IMAGES=1 AGENT_FAKE=$(AGENT_FAKE) docker compose up --build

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
## tags-v1, into reports/ms3/tagging-eval/summary.md (runs saved under data/tag_eval/). ARGS="--report-only" rebuilds
## the reports from saved runs
RUNS ?= 2
tag-eval:
	docker compose run --rm --build --entrypoint "uv run --frozen --no-sync python -m src.evaluate" tag --prompt $(PROMPT) --runs $(RUNS) $(ARGS)

## make describe [ARGS="--limit 20" | ARGS="--dry-run"]: generated descriptions for a 10%-per-style WikiArt sample,
## written locally by Gemma 4 (Kyle). Runs on your Mac, not in Docker (MLX needs the Apple GPU); stop with Ctrl+C,
## run again to resume. Output: data/descriptions/desc-v1/. See services/describe/README.md
describe:
	cd services/describe && uv run --frozen python src/describe.py $(ARGS)

## make describe-tidy [ARGS="--dry-run"]: after a run, fix the model's garbled words ("somい" -> "somber") and strip
## markdown italics in data/descriptions/desc-v1/wikiart.jsonl; prints every change
describe-tidy:
	cd services/describe && uv run --frozen python src/tidy.py $(ARGS)

## make eda: profile the raw AIC records and the WikiArt CSV (columns, empty values, frequencies, text, images,
## overlap, raw -> catalog audit) into reports/ms3/eda/eda-<DATA_VERSION>.html, in the explore container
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
	@docker compose build --quiet api
	docker compose run --rm --no-deps -v ./examples:/repo/examples api \
	  uv run --frozen --no-sync python -m polyhistor_search.rag_example --brief "$(BRIEF)" --out /repo/$(OUT) $(RAG_ARGS)

## make logs: save the last run's logs to reports/ms2/logs/, one section per container in pipeline order
## (ChromaDB's and nginx's own output left out). It only selects and orders: each line is exactly what the container
## printed. Name the file: make logs LOG=2-run-fixture.log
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

# ---- The agents ------------------------------------------------------------------------------------------------

## make exhibit BRIEF="The modern city, 1860-1930" [LENSES=visual,artist] [SIZE=10]: run every lens on one brief and
## save the whole result (themes, candidates, links with evidence, the exhibit) to examples/exhibits/. Starts ChromaDB,
## the API and the tools if they aren't running (on the data already on this machine). Needs ANTHROPIC_API_KEY in .env;
## costs real API credits (roughly a few cents to $0.50 per brief).
LENSES ?=
SIZE ?= 10
exhibit:
	@docker compose build --quiet api agent
	@docker compose up -d --no-deps chromadb api
	@echo "waiting for the API to load its models and indexes..."; \
	  until docker compose exec -T api python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')" 2>/dev/null; do sleep 2; done
	docker compose run --rm --no-deps agent uv run --frozen --no-sync python -m src.cli "$(BRIEF)" --lenses "$(LENSES)" --size $(SIZE)

## make exhibit-viewer: open the agent viewer on the newest run (services/agent/viewer/index.html, in your browser)
exhibit-viewer:
	@open services/agent/viewer/index.html 2>/dev/null || xdg-open services/agent/viewer/index.html 2>/dev/null || \
	  echo "Open services/agent/viewer/index.html in your browser"

# ---- Checks and tests: the gate (CI runs the same targets: .github/workflows/ci.yml) ---------------------------

## make check: everything a change must pass, in order, stopping at the first failure: the lint, then every service's
## tests with their coverage. CI runs these same targets on every push and pull request (Lecture 9's `just check`).
check: lint test

## make lint: the Python (ruff: format and rules, ruff.toml), the Dockerfiles (hadolint, .hadolint.yaml) and the CI
## workflows (actionlint). Each tool runs from its own pinned image, so nothing is installed on this machine.
## make format fixes what it can: the format, and the lint fixes ruff can make safely.
RUFF = docker run --rm -v "$(CURDIR)":/repo -w /repo ghcr.io/astral-sh/ruff:0.15.0
lint:
	@echo "=== ruff (format and rules) ==="
	@$(RUFF) format --check .
	@$(RUFF) check .
	@echo "=== hadolint (Dockerfiles) ==="
	@docker run --rm -i -v "$(CURDIR)":/repo -w /repo hadolint/hadolint:v2.12.0 hadolint services/*/Dockerfile deploy/k8s/Dockerfile
	@echo "=== actionlint (CI workflows) ==="
	@docker run --rm -v "$(CURDIR)":/repo -w /repo rhysd/actionlint:1.7.7 -color

format:
	@$(RUFF) format .
	@$(RUFF) check --fix .

## make hook: once per clone, installs the git hook (.pre-commit-config.yaml) that checks each commit before it is
## made: ruff, whitespace, YAML, large files, no .env. The tests stay out of it (they need Docker and minutes): CI runs
## them. Needs uv. Skip it once with git commit --no-verify; CI still checks.
hook:
	uvx pre-commit install

## make test: every service's tests, each inside its own container. make test-<service> runs one (e.g. make test-api).
## Tests are mounted at run time (not baked into the images) and pytest is added on the fly, so images and lockfiles
## stay as they are. They never touch data/.
##   Kinds: unit (one function) and integration (several parts, with stand-ins for what is outside: a temporary catalog,
##   a fake Claude) run here. System tests need a running service and are marked `system`: make test-api-live.
##   Coverage: each run measures the service's own code (src/), prints the lines no test runs, writes
##   coverage/<service>.xml and coverage/<service>-html/, and fails below the service's floor (COV_FLOOR, 70%: MS5).
PYTEST = uv run --frozen --no-sync --with "pytest>=8,<9" --with "pytest-cov>=6,<7" python -m pytest -v --no-header \
	-p no:cacheprovider
COV_FLOOR = 70
# $(call COV,<service>[,<floor>]): the options above, for one service
COV = -m "not system" --cov=src --cov-report=term-missing --cov-report=xml:/coverage/$(1).xml \
	--cov-report=html:/coverage/$(1)-html --cov-fail-under=$(or $(2),$(COV_FLOOR))
TEST_RUN = docker compose run --rm --no-deps -e COVERAGE_FILE=/tmp/.coverage -v ./coverage:/coverage
test: test-ingest test-preprocess test-index-images test-polyhistor-clip test-index-text test-api test-agent test-describe test-tag test-data-versioning test-frontend

# ingest and index-text start below 50% (39, 49): their floors sit just under where they are today, so coverage can't
# fall, and their owners raise them to 50
test-ingest:
	@docker compose build --quiet ingest
	@echo "=== ingest ==="
	@$(TEST_RUN) -v ./services/ingest/tests:/repo/services/ingest/tests ingest $(PYTEST) tests $(call COV,ingest,90)

test-preprocess:
	@docker compose build --quiet preprocess
	@echo; echo "=== preprocess ==="
	@$(TEST_RUN) -v ./services/preprocess/tests:/repo/services/preprocess/tests preprocess $(PYTEST) tests \
	  $(call COV,preprocess,90)

test-index-images:
	@docker compose build --quiet index-images
	@echo; echo "=== index-images ==="
	@$(TEST_RUN) -v ./services/index_images/tests:/repo/services/index_images/tests index-images $(PYTEST) tests \
	  $(call COV,index-images,95)

## make test-polyhistor-clip: the shared CLIP package (packages/polyhistor_clip), in the index-images container, which has
## it installed; coverage of the package itself. ARGS="-m system --no-cov" runs the test that loads the real model instead.
test-polyhistor-clip:
	@docker compose build --quiet index-images
	@echo; echo "=== polyhistor-clip (packages/polyhistor_clip) ==="
	@$(TEST_RUN) -v ./packages/polyhistor_clip/tests:/repo/packages/polyhistor_clip/tests index-images $(PYTEST) \
	  ../../packages/polyhistor_clip/tests -m "not system" --cov=polyhistor_clip --cov-report=term-missing \
	  --cov-report=xml:/coverage/polyhistor-clip.xml --cov-report=html:/coverage/polyhistor-clip-html \
	  --cov-fail-under=90 $(ARGS)

test-index-text:
	@docker compose build --quiet index-text
	@echo; echo "=== index-text ==="
	@$(TEST_RUN) -v ./services/index_text/tests:/repo/services/index_text/tests index-text $(PYTEST) tests \
	  $(call COV,index-text,75)

test-api:
	@docker compose build --quiet api
	@echo; echo "=== api, and the shared packages (packages/polyhistor_schema, packages/polyhistor_search) ==="
	@$(TEST_RUN) -v ./services/api/tests:/repo/services/api/tests \
	  -v ./packages/polyhistor_schema/tests:/repo/packages/polyhistor_schema/tests \
	  -v ./packages/polyhistor_search/tests:/repo/packages/polyhistor_search/tests \
	  api $(PYTEST) tests ../../packages/polyhistor_schema/tests ../../packages/polyhistor_search/tests \
	  $(call COV,api) --cov=polyhistor_schema --cov=polyhistor_search

## make test-system: the system tests, on the whole app running. Starts every container on the committed 50-painting
## fixture (DATA_VERSION=fixture: the pipeline builds its catalog and indexes, downloading its 50 images) with fake
## lenses and no key (no cost), waits for the API, then runs the API's live tests (services/api/tests/test_live.py) and
## the user's flows through the page's nginx (tests/system/). Not hermetic (it downloads), so it is its own CI job.
## Leaves the app running at http://localhost:3000; make down stops it.
SYSTEM_ENV = DATA_VERSION=fixture INGEST_MODE=fixture DOWNLOAD_IMAGES=1 AGENT_FAKE=1 ANTHROPIC_API_KEY=
test-system:
	@echo "=== the app on the fixture (the first run builds every image and runs the pipeline: several minutes) ==="
	$(SYSTEM_ENV) docker compose up --build --detach --quiet-pull chromadb api agent frontend
	@echo "waiting for the API to answer"
	@for i in $$(seq 1 60); do curl -sf http://localhost:$${API_HOST_PORT:-8000}/health > /dev/null && exit 0; \
	  sleep 5; done; echo "the API did not start within 5 minutes"; docker compose logs api; exit 1
	@echo; echo "=== system: the API (services/api/tests/test_live.py) ==="
	@$(TEST_RUN) -e API_URL=http://api:8000 -v ./services/api/tests:/repo/services/api/tests api $(PYTEST) \
	  tests/test_live.py -m system
	@echo; echo "=== system: the user's flows through the page (tests/system) ==="
	@$(TEST_RUN) -e APP_URL=http://frontend -v ./tests/system:/repo/tests/system agent $(PYTEST) /repo/tests/system

test-agent:
	@docker compose build --quiet agent
	@echo; echo "=== agent ==="
	@$(TEST_RUN) -e ANTHROPIC_API_KEY= -v ./services/agent/tests:/repo/services/agent/tests agent $(PYTEST) tests \
	  $(call COV,agent)

## make test-describe: describe.py and tidy.py without the model: the sample, the prompt details, resuming, tidying,
## and whole runs with a fake mlx_vlm. MLX only installs on Apple Silicon, so the tests run in the preprocess container
## (it has pandas; Pillow is added on the fly like pytest). The one test that loads the real model is a system test,
## run by hand on a Mac: see services/describe/README.md
test-describe:
	@docker compose build --quiet preprocess
	@echo; echo "=== describe (in the preprocess container; the model stays on a Mac) ==="
	@$(TEST_RUN) -v ./services/describe:/repo/services/describe -w /repo/services/describe preprocess \
	  uv run --frozen --no-sync --project /repo/services/preprocess --with "pytest>=8,<9" --with "pytest-cov>=6,<7" \
	  --with "pillow>=10" python -m pytest -v --no-header -p no:cacheprovider tests $(call COV,describe,95)

# ---- Housekeeping ------------------------------------------------------------------------------------------------

## make clean: stop everything and delete generated data (keeps the git-tracked .dvc pointer files)
clean:
	docker compose down -v
	git clean -fdX -- data/

## make lock: refresh every service's uv.lock after editing its pyproject.toml
lock:
	@for s in ingest preprocess index_images index_text api agent data_versioning tag; do echo "== $$s"; (cd services/$$s && uv lock); done

## make cloud-evidence: the deployed services as Cloud Run describes them, their logs and a smoke test, into reports/ms4/cloudrun.
cloud-evidence:
	bash deploy/evidence.sh

## make test-tag: the tagger with a fake Claude (prompts, cleaning, inputs, requests, whole runs), the sample and the eval metrics.
test-tag:
	@docker compose build --quiet tag
	@echo; echo "=== tag ==="
	@$(TEST_RUN) --entrypoint "" -v ./services/tag/tests:/repo/services/tag/tests tag $(PYTEST) tests $(call COV,tag,73)

## make test-data-versioning: dvc_tool.sh on a throwaway git repo with a fake dvc (bash: no coverage figure).
test-data-versioning:
	@docker compose build --quiet data-versioning
	@echo; echo "=== data-versioning ==="
	@docker compose run --rm --no-deps --entrypoint "" -w /opt/data_versioning data-versioning $(PYTEST) /repo/services/data_versioning/tests

## make test-frontend: js/model.js with node's test runner, and ESLint on every module (services/frontend/package.json, eslint.config.mjs).
test-frontend:
	@echo; echo "=== frontend ==="
	@docker run --rm -v "$(CURDIR)/services/frontend:/app" -w /app node:22-alpine sh -c "npm install --no-audit --no-fund --silent && npm test && npm run lint"
