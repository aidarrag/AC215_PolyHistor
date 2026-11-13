# MS3 Evidence

Unedited command output and screenshots from the Milestone 3 work. The API deployed serverless on Cloud Run, its tests against the live URL, logging and monitoring, the agent layer with the concept-graph page, and `data-v2`. Paths are relative to this folder; the commands that produced each file are given so they can be re-run.

## Serverless deployment: the API on Cloud Run

| File | What it is | Produced by |
| --- | --- | --- |
| `cloudrun/service.txt` | The deployed service as Cloud Run describes it: image tag (`<data version>-<commit>`), the bucket volume mounted at `/bucket`, environment, 4 GiB / 2 CPU, port 8000, the URL | `gcloud run services describe polyhistor-api --region us-central1` |
| `cloudrun/logs.txt` | The service's log at start-up and under requests: the mount, `START` / `LOADED` / `READY` (catalog, tags, both indexes), then one line per search | `gcloud run services logs read polyhistor-api --region us-central1 --limit 100` |
| `cloudrun/requests.txt` | Six timed searches on the live URL (status code and wall time each; the first includes the cold start) | the loop in [deploy/README.md](../../deploy/README.md) |
| `cloudrun/test_live.txt` | `services/api/tests/test_live.py` against the deployed URL: health names the data version, text / image / combined search answer, a record and its image are served, the date filter holds (5 passed) | `API_URL=<url> make test-api-live` |
| `cloudrun/metrics.png` | The Cloud Run Metrics tab for the service: request count, latency, container memory and instance count during the runs above | Console → Cloud Run → polyhistor-api → Metrics |

How it is deployed, and how to reproduce it from a clean GCP project: [deploy/README.md](../../deploy/README.md) (`make cloud-setup`, `make release-data`, `make deploy-api`).

## Logging and monitoring

Every container logs one readable line per step, stamped with the data version (`packages/polyhistor_schema/logging.py`); `LOG_FORMAT=json` turns the same lines into structured JSON, which is how the Cloud Run service runs, so each step is a queryable entry in Cloud Logging (`jsonPayload.step`, `jsonPayload.dataset_version`). `cloudrun/logs.txt` and `cloudrun/metrics.png` above are the deployed service's logs and dashboard; `logs/` below has the same logging locally.

## Tests

| File | What it is | Produced by |
| --- | --- | --- |
| `logs/tests-<date>.log` | Every service's tests, run inside its container: ingest, preprocess (including the WikiArt catalog mapping), index-images, index-text, api (including the in-memory text search used on Cloud Run and the shared packages), agent (the lens loop with a fake Claude, the orchestrator, the fake lenses) | `make test` |
| `cloudrun/test_live.txt` | The API's system tests against the live service (see above) | `make test-api-live` |

## The agent layer and the page

| File | What it is | Produced by |
| --- | --- | --- |
| `frontend/01-generate-review.png` | The concept-graph page after a generation: the exhibit grid in the orchestrator's order, the ring of themes grouped by lens, the paintings inside, the Lenses tab | the page at localhost:3000, fake lenses |
| `frontend/02-locked-theme-selected-painting.png` | A locked theme and a selected painting: its catalog record, theme chips with strength, and every lens's explanation with the kind of evidence behind it | same |
| `frontend/03-session-weights.png` | The Session tab: lens weights and a preference pair | same |
| `frontend/04-real-artist-lens-data-v2.png` | The page with the artist lens running for real against the deployed API on `data-v2`: WikiArt paintings in the exhibit, a generated description in the painting pane | `AGENT_FAKE=visual,historical,literary`, the page and agents local, the API on Cloud Run |
| `agent/artist-lens-cloud-api.log` | The agent service's log for that run: the lens's turns (`THINKING`, `TOOLS`), the tool calls against the deployed API, the submission, token counts (with the prompt-cache share), the curator's merge | `docker compose logs agent` |

The page runs with no API key through fake lenses (`AGENT_FAKE=1`, `services/agent/src/fake.py`): the same contract, canned results, so the whole app works from a fresh clone and the tests never spend credits.

## Data: `data-v2`

| File | What it is | Produced by |
| --- | --- | --- |
| `logs/pipeline-data-v2.log` | The pipeline building `data-v2`: the AIC snapshot, preprocess joining the 10,660 described WikiArt paintings (`WIKIART_SOURCE=described`; images reused and copied, the 23 AIC refusals logged), the text index (12,613 chunks) and the image index (12,511 images) | `DATA_VERSION=data-v2 INGEST_MODE=aic DOWNLOAD_IMAGES=1 WIKIART_SOURCE=described make pipeline` |
| `tagging-eval/` | The LLM-tag prompt versions scored on a 40-painting eval set (`summary.md` and one file per prompt) | `make tag-eval` |
| `eda/` | A profile of the raw data | `make eda` |
| `logs/run-20261018-1559.log` | The tagging run over the full WikiArt set | `make tag-batch` |

The version itself is in the bucket under DVC (`data/processed/data-v2.dvc`, `data/indexes/data-v2/*.dvc`) and as a plain release for the deployed API (`releases/data-v2/`); `make pull-data` fetches it. The generated descriptions it joins are documented in [services/describe](../../services/describe/README.md).
