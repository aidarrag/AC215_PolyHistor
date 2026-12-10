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

The same containers on Kubernetes (a laptop cluster with kind, then GKE) are in [k8s/](k8s/README.md).

Then `API_URL=https://<service url> make test-api-live` runs `services/api/tests/test_live.py` against it.

How the deployed API differs from `make run`: no ChromaDB container, so the text index is the saved vectors loaded
into memory and searched exactly with numpy (`CHROMA_MODE=embedded`, `packages/polyhistor_search/text.py`; the API
image only carries the HTTP Chroma client); no `./data` volume, so `DATA_DIR` points into the bucket mount, which is
read through Cloud Storage FUSE; the container listens on 8000, so the service is deployed with `--port 8000`.
Everything else is the same image and code. Cold start (scale-to-zero) is 10–20 s: CLIP, bge and the vectors into
memory. `make deploy-api WARM=1` keeps one instance up for a demo.

## The whole app on Cloud Run (Milestone 4)

The agents and the page join the API as two more services, so the app has one public URL. Same recipe (build for
amd64, push, `gcloud run deploy`), with two things the API didn't need: a secret, and a private service.

| Script | Make target | When | What |
| --- | --- | --- | --- |
| `cloudrun-setup-app.sh` | `make cloud-setup-app` | once per project (idempotent), after `make cloud-setup` | Secret Manager and Compute APIs; the agents' and the page's runtime service accounts; `ANTHROPIC_API_KEY` from `.env` into the secret `anthropic-api-key`, readable by the agents' account only; Private Google Access on the default subnet |
| `cloudrun-deploy-agent.sh` | `make deploy-agent` (`REAL=1`, `PUBLIC=1`) | after every change to `services/agent` or the packages | build, push, deploy `polyhistor-agent` with `API_URL` = the API's URL, the key mounted from the secret, `AGENT_FAKE=1` unless `REAL=1`, `--ingress internal` unless `PUBLIC=1`, one instance with the CPU always on |
| `cloudrun-deploy-frontend.sh` | `make deploy-frontend` | after every change to `services/frontend`, or after the agents are first deployed | build, push, deploy `polyhistor-frontend` (nginx, public) with `API_UPSTREAM` and `AGENT_UPSTREAM` = the two services' URLs and Direct VPC egress when the agents are internal; then the page, `/api/health` and `/agent/health` through it |
| `cloudrun-undeploy.sh` | `make undeploy-app` | when the demo is over | delete the three services (images, data release and secret stay; `--no-build` redeploys bring them back in about a minute each) |

`make deploy-app` runs `deploy-api`, `deploy-agent`, `deploy-frontend` in order and prints the app's URL.

**Why the agents are private.** Every brief is one Opus call plus four Haiku loops, paid with our key, so the agent
service must not be callable from the internet. nginx cannot sign requests with an identity token, so instead of IAM
the gate is the network: the agents accept only requests from inside the project's VPC (`--ingress internal`), and the
page's service sends its traffic through that VPC (Direct VPC egress on the default subnet, with Private Google
Access on). The page is the only way in, and the page deploys with fake lenses unless you choose `REAL=1`. For a
smoke test on the agents' own URL, or if the VPC step fails in a project, `PUBLIC=1` opens it; delete it after.

**Why one agent instance.** Exhibit jobs live in the agent process's memory (`services/agent/src/jobs.py`) and run
in the background between the page's polls. `--max-instances 1` keeps every poll on the instance that holds the job;
`--no-cpu-throttling` keeps the job running while no request is being served. With more instances the jobs would
move to a shared store (Redis, Firestore), which is Milestone 5's question together with Kubernetes.

**What the page needs on Cloud Run.** The nginx config looks the upstreams up per request through a DNS `resolver`;
in compose that is Docker's (`127.0.0.11`), on Cloud Run it is the metadata server, so the image takes it from
`RESOLVER` (`services/frontend/Dockerfile`) and the deploy script sets `169.254.169.254`. Everything else in the
image is unchanged: the same `API_UPSTREAM` / `AGENT_UPSTREAM` that point at the compose containers locally point
at the two Cloud Run URLs there.

```bash
make cloud-setup-app                                # once: secret, accounts, the subnet
make deploy-app                                     # api (if changed), agents (fake), page; prints the URL
make deploy-agent REAL=1                            # the lenses and the curator for real (spends credits)
make undeploy-app                                   # when done
```
