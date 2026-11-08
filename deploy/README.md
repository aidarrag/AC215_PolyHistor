# deploy

The API on Cloud Run (Milestone 3's serverless deployment), as three scripts with their settings in `.env`
(`GCP_PROJECT`, `GCP_REGION`, `GCS_BUCKET`, `DATA_VERSION`; see `.env.example`). Owner: Alex. The walkthrough with
every command explained is the "Cloud Run guide" tab of the team's MS3 plan; this is the short version.

| Script | Make target | When | What |
| --- | --- | --- | --- |
| `cloudrun-setup.sh` | `make cloud-setup` | once per GCP project (idempotent: re-run to repair) | enable APIs; Artifact Registry repo; the API's runtime service account with Storage Object Viewer on the bucket; your deployer roles |
| `release-data.sh` | `make release-data` | once per data version, after `make pull-data` | copy `data/{processed,indexes}/<version>` and `data/tags/<tags>` to `gs://<bucket>/releases/<version>/` as plain files (DVC's own layout in the bucket is a hashed cache the API can't read) |
| `cloudrun-deploy.sh` | `make deploy-api` (`WARM=1` / `COLD=1`) | after every code change | build the image for linux/amd64, push, `gcloud run deploy` with the bucket mounted at `/bucket` and `CHROMA_MODE=embedded`, then `/health` and one search on the URL |
| `env.sh` | — | sourced by the others | reads `.env`, derives the image name, tag (`<data version>-<commit>`) and service-account address |

Then `API_URL=https://<service url> make test-api-live` runs `services/api/tests/test_live.py` against it.

How the deployed API differs from `make run`: no ChromaDB container, so the text index is the saved vectors loaded
into memory and searched exactly with numpy (`CHROMA_MODE=embedded`, `packages/polyhistor_search/text.py`; the API
image only carries the HTTP Chroma client); no `./data` volume, so `DATA_DIR` points into the bucket mount, which is
read through Cloud Storage FUSE; the container listens on 8000, so the service is deployed with `--port 8000`.
Everything else is the same image and code. Cold start (scale-to-zero) is 10–20 s: CLIP, bge and the vectors into
memory. `make deploy-api WARM=1` keeps one instance up for a demo.
