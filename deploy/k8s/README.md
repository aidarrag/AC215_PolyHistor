# Kubernetes

The same three containers as `make run` (the page, the agents, the API), on a Kubernetes cluster: on your laptop
with kind, and on Google Cloud with GKE. Owner: Kyle. The layout follows the course's
[cheese-app-v3](https://github.com/dlops-io/cheese-app-v3) tutorial: one set of manifests in `base/`, and one small
folder per cluster on top.

| In the cluster | What it is | Copies |
| --- | --- | --- |
| `frontend`, a Deployment | nginx with the page; forwards `/api/*` to `api` and `/agent/*` to `agent`, so the browser talks to one Service | 2 |
| `api`, a Deployment | search (CLIP, bge and FAISS in the pod's memory), records, tags, images. Keeps nothing between requests, so it is the one we scale | 1, then `kubectl scale` or the autoscaler |
| `agent`, a Deployment | the four lenses, the orchestrator and the curator | 1, always (see [Known limits](#known-limits)) |
| `polyhistor-data`, a volume | the catalog, both indexes, the tags and the images, read-only | the laptop's `data/` on kind, the bucket on GKE |

There is no ChromaDB in the cluster: the API searches the saved text vectors in memory (`CHROMA_MODE=embedded`), as
it does on Cloud Run. The pipeline containers (ingest, preprocess, the indexes, tag) are batch jobs and stay on a
laptop.

## On your laptop (kind)

Docker is the only thing you need: kind and kubectl run in a tools container (`Dockerfile`, opened by `shell.sh`;
its first build takes a few minutes).
Give Docker at least 8 GB of memory (Docker Desktop: **Settings > Resources**): an API pod holds about 1.9 GB, and
with three of them about 1.7 GB is left. Keep port 3100 free, and have `data-v2` on disk (`make pull-data`).

```bash
make kind-up        # a cluster of three nodes, each a Docker container, with metrics-server (about a minute)
make kind-deploy    # build the three images, copy them into the nodes, start the app: http://localhost:3100
```

The first `make kind-deploy` takes several minutes: the API's image is 6 GB (the models are baked in) and is copied
into both workers. The lenses are fake (they answer from their fixture: no key, no cost), which is all scaling
needs. `make kind-deploy REAL=1` puts `ANTHROPIC_API_KEY` from `.env` into a Secret and runs them for real.

Every `kubectl` command below runs in the tools container: `make k8s-shell` opens a shell in it, already pointed at
the cluster and the `polyhistor` namespace.

```bash
kubectl get deployments,pods,services -o wide
```

## Scaling

**By hand.** The API starts with one pod. Run three, then one again:

```bash
kubectl scale deployment api --replicas=3
kubectl get pods -l app=api -w            # each new pod is Ready once it has loaded the models and the vectors
kubectl scale deployment api --replicas=1
```

The page keeps working throughout, whichever pod answers: the API keeps nothing between requests.

**Under load.** In a second shell (`make k8s-shell`), watch the pods and their CPU; in the first, send searches:

```bash
kubectl get pods,hpa -w
```

```bash
scripts/load.sh 300 8      # 300 combined searches through the page, 8 at a time (make kind-load N=300 P=8)
```

Each search is a CLIP and a bge model call on an API pod's CPU. They never call Claude, so they cost nothing.

**By itself.** The autoscaler (`hpa.yaml`) keeps between 1 and 3 API pods and adds one while they use more than 70%
of the CPU they asked for. It is not applied by default, so that scaling by hand stays visible:

```bash
kubectl apply -f hpa.yaml
scripts/load.sh 600 8
kubectl delete -f hpa.yaml      # back to scaling by hand
```

**All of it, as one script.** `scale-demo.sh` runs the three steps above in order and prints every command with the
time before it runs, so its output is the record (about 6 minutes):

```bash
scripts/scale-demo.sh | tee /repo/reports/ms5/k8s/kind-scaling.log
```

What we saw on a laptop (10 CPUs, 8 GB for Docker), in
[reports/ms5/k8s/kind-scaling.log](../../reports/ms5/k8s/kind-scaling.log):

| By hand | One API pod | Three API pods |
| --- | --- | --- |
| 300 searches, 16 at a time | 43 s, 95% within 2.5 s | 16 s, 95% within 2.0 s |
| A new pod is Ready | | about 7 s after `kubectl scale` |

| With the autoscaler, 1200 searches, 16 at a time | |
| --- | --- |
| A second pod is wanted | about 15 s after the load starts |
| All three pods are Ready | about 45 s after the load starts |
| The 1200 searches | all answered, in 79 s, 95% within 2.3 s |
| Afterwards | back to one pod about 70 s after the load stops |

Each API pod may use 2 CPUs at most (`base/api.yaml`), as on Cloud Run. Without that limit one pod takes every CPU
the laptop has, and three pods are no faster than one: on a laptop they share the same CPUs. On GKE each node
brings its own.

## Look inside

| Command | What it shows |
| --- | --- |
| `kubectl top pods` | each pod's CPU and memory, from metrics-server |
| `kubectl logs deployment/api -f` | one API pod's log, as it happens |
| `kubectl describe pod <pod name>` | where the pod runs, its probes and its recent events |
| `kubectl get events --sort-by=.lastTimestamp` | what the cluster did, newest last |
| `kubectl delete pod <an api pod>` | the Deployment replaces it; with two or more pods the page never notices |

```bash
make kind-down      # delete the cluster; data/ and the images stay
```

## On Google Cloud (GKE)

The same `base/` on a GKE cluster, made with Pulumi as in the course's tutorial. **Status: it ran on GKE on
9 December 2026**, in the team's project: the page, search, the paintings' images from the bucket, an exhibit with
the fake lenses, and scaling by hand and by the autoscaler ([what we saw](#what-we-saw-on-gke)). The cluster is
deleted between uses, so the address below answers only while one is up.

| | On the laptop | On GKE |
| --- | --- | --- |
| The cluster | `kind.yaml`: three containers | `pulumi/`: a network with Cloud NAT, a zonal cluster, three `e2-standard-2` nodes |
| The images | built for the laptop, copied into the nodes | built for `linux/amd64`, pushed to Artifact Registry, deployed by digest |
| The data | the `data/` folder | the bucket, mounted read-only by the Cloud Storage FUSE driver; `DATA_DIR` is one release in it, as on Cloud Run |
| Who may read the data | anyone on the laptop | the API's pods only: Workload Identity gives their ServiceAccount one role on the bucket, with no key file |
| The page | `localhost:3100`, a port on the nodes | a Gateway: Google's load balancer on a fixed public address |

The `gke-*` commands act as you on Google Cloud. **Log in once** on the laptop, and put `GCP_PROJECT` in `.env`:

```bash
gcloud auth application-default login
```

The tools container reads that login (read-only), so `gcloud`, `kubectl`, `docker push` and Pulumi inside it all
act as you. No key file is created.

**Once per project**, by someone who may change its access (Owner, or Editor with Project IAM Admin):

```bash
make gke-setup      # APIs, the registry, the page's fixed address, what the nodes' account (gke-nodes) may do
```

It creates nothing that runs. The data must be in the bucket once per version (`make release-data`, the same
release Cloud Run reads).

**Then**, as someone who may create clusters in the project and change who reads the bucket (Editor, Kubernetes
Engine Admin, Storage Admin):

```bash
make gke-up         # the cluster, with Pulumi: about 12 minutes
make gke-deploy     # build and push the three images, start the app, print its address (fake lenses; REAL=1 for real)
```

The first `make gke-deploy` took 12 minutes with the images already built: most of it is pushing the API's image
and waiting for Google's load balancer. `make gke-deploy` again after a code change replaces pods one at a time,
and only where an image or a setting changed; with nothing changed it took 21 seconds and replaced no pod.
`make k8s-shell` now points at GKE (`kubectl config get-contexts` lists both clusters), and everything in
[Scaling](#scaling) and [Look inside](#look-inside) works there with the app's address:

```bash
scripts/load.sh 300 8 http://<the app's address>
scripts/scale-demo.sh http://<the app's address> | tee /repo/reports/ms5/k8s/gke-scaling.log
```

### What we saw on GKE

Three `e2-standard-2` nodes (2 CPUs and 8 GB each), one API pod per node at most, the app at
`http://136.81.125.16`. The record is [reports/ms5/k8s/gke-scaling.log](../../reports/ms5/k8s/gke-scaling.log);
what was running is in [gke-deployed.log](../../reports/ms5/k8s/gke-deployed.log).

| By hand | One API pod | Three API pods |
| --- | --- | --- |
| 300 searches, 16 at a time | 78 s, 95% within 4.6 s | 33 s, 95% within 3.3 s |
| A new pod is Ready | | 2 min 20 s after `kubectl scale` on a node that has never run one (it pulls the 6 GB image first, about 90 s); about a minute once the node has the image |

| With the autoscaler, 1200 searches, 16 at a time | |
| --- | --- |
| Two more pods are wanted | about 25 s after the load starts (CPU at 170% of what the pod asked for) |
| All three pods are Ready | about 1 min 40 s after the load starts |
| The 1200 searches | all answered, in 177 s, 95% within 4.5 s |
| Afterwards | back to one pod about 75 s after the load stops |

A node gives a pod at most its 2 virtual CPUs, which are slower than a laptop's cores, so every time is longer
than on kind. The gain is similar: three pods answer the same searches in under half the time, and here each pod
has a node's CPUs to itself. A new pod also takes longer to be Ready (about a minute against 7 s): it loads the
models on those CPUs and reads the vectors and the catalog from the bucket, not from a local disk. We did not
measure the two parts separately.

The cluster costs about $0.25 an hour while it exists (three nodes, the load balancer, Cloud NAT). Delete it when
you are done; the address, the images and the bucket stay, so the two commands above bring the app back on the same
URL:

```bash
make gke-down       # the workloads and the load balancer first, then the cluster: about 13 minutes
```

## Continuous deployment (CD)

A commit on `main` with `/deploy-app` in its message deploys the app to the GKE cluster, as in the course's
cheese-app-v4. [.github/workflows/deploy-app.yml](../../.github/workflows/deploy-app.yml) runs the whole CI first
([ci.yml](../../.github/workflows/ci.yml), called as a reusable workflow) and, only if it passes, runs `make
gke-deploy` on GitHub's runner: the same script, in the same tools container, as on a laptop. It signs in as its own
service account, `github-deployer`, with a key kept in a repository secret.

```bash
git commit -m "Brighter section titles /deploy-app"    # on main: in practice the PR's merge commit, see below
git push
```

Or **Actions > Deploy app > Run workflow**, with no commit. In the **Actions** tab, the run shows **CI**, then
**Deploy to GKE**; the run's summary has the deployed commit, the pods and the app's address. Pods are replaced one
at a time and only where an image or a setting changed, so the page stays up during a deploy (the agent pod is the
exception: an exhibit being generated during a deploy is lost; see [Known limits](#known-limits)).

With GitHub Flow, the commit that lands on `main` is the PR's merge commit: put `/deploy-app` in its message (edit it
in the **Merge pull request** box), or press **Run workflow** after merging. GitHub reads only the newest commit of a
push.

**Why a merge doesn't deploy on its own.** Every merge to `main` runs the whole CI, so `main` is always deployable; the
deploy itself is one phrase away, on purpose:

- The cluster exists only around demos and tests (`make gke-up` / `make gke-down`): it bills by the hour, and the course
  credits are finite. A deploy on every merge would go red whenever it's down, and a red `main` would teach us to
  ignore red.
- Most merges don't change what runs (docs, evidence, tests). Rebuilding and rolling out the pods for them would cost
  ten to twenty minutes of runner time and an agent restart, which drops any exhibit being generated.
- It's the course's own pattern: cheese-app-v4's `deploy-app.yml` deploys on `/deploy-app` in the commit message, and
  retrains on `/run-ml-pipeline`, the same way.

To make every merge deploy instead, delete the `contains(github.event.head_commit.message, '/deploy-app')` condition in
the `ci` job of [deploy-app.yml](../../.github/workflows/deploy-app.yml); the deploy job then fails, and says so,
whenever no cluster is up.

| | |
| --- | --- |
| What it deploys | the three images built from that commit, tagged with it, pinned by digest; data from `.env.example` (`DATA_VERSION`, `TAGS_VERSION`, the bucket) |
| Lenses | fake (no cost) unless the repository variable `REAL_LENSES` is `1` and the secret `ANTHROPIC_API_KEY` is set |
| Where | the cluster that exists. CD does not create or delete it (`make gke-up` / `make gke-down`: it costs money while up); with no cluster the deploy job fails and says so |
| One at a time | a second deploy waits for the first (`concurrency: gke-deploy`) |
| What the account may do | push images, apply the workloads, read the address and the data release. Not create or delete clusters, change access, or read the Anthropic key |

**Once per project** (an Owner, or Editor with Project IAM Admin and Service Account Key Admin), after `make gke-setup`:

```bash
make gke-ci-setup   # github-deployer, its four roles, a key in deploy/k8s/.local/github-deployer.json; prints the next commands
```

Then, as a repository admin (Settings > Secrets and variables > Actions, or with `gh`):

```bash
gh secret set GOOGLE_APPLICATION_CREDENTIALS < deploy/k8s/.local/github-deployer.json
gh variable set GCP_PROJECT --body <the project ID>
rm deploy/k8s/.local/github-deployer.json      # the key now lives in GitHub only
```

## Gemini for testing (no Anthropic credits)

A brief with real lenses spends Anthropic credits: four twelve-turn Haiku searches and one Opus call. For testing the
deployed app without that, the agents can send the same calls to Gemini on Vertex AI instead, pay per token (Gemini
3.5 Flash-Lite: about $0.30 per million tokens in, $2.50 out, so a brief is cents): `LLM_PROVIDER=openai` in the
agent's environment, with Vertex AI's OpenAI-compatible endpoint as `OPENAI_BASE_URL`
([services/agent/src/openai_compat.py](../../services/agent/src/openai_compat.py) translates `messages.create` both
ways: tools, tool calls and results; images are dropped, so a lens reads only the text a tool returned). The real
deployment keeps `LLM_PROVIDER=anthropic`.

[scripts/llm.sh](scripts/llm.sh) switches the deployed agents with `kubectl set env` on the agent Deployment (the
variables win over its ConfigMaps and survive a deploy; a brief in progress is lost when the pod is replaced):

| | |
| --- | --- |
| `make gemini-setup` | once: the Vertex AI API, and `roles/aiplatform.user` for the agent pod's identity (the namespace's default ServiceAccount, through Workload Identity: no key anywhere) |
| `make agent-gemini` | the agents call Gemini, every lens real: the lenses on Gemini 3.5 Flash-Lite, the curator on Gemini 3.8 Flash. `GEMINI_MODEL=...` and `GEMINI_CURATOR_MODEL=...` choose others |
| `make agent-anthropic` | back to the deploy's settings |
| `make llm-status` | what the agents call now |

The pod asks the metadata server for a token (`OPENAI_API_KEY=metadata`), renewed before it expires. On a laptop
with compose the same works with `OPENAI_API_KEY=$(gcloud auth print-access-token)` (good for an hour) and the
Vertex URL in `.env.example`. The switch needs a deploy that includes `openai_compat.py`: on an older agent image
the variables do nothing and real lenses answer 503.

**The curator is on the larger model.** On Flash-Lite the lenses work, but the curator's answer usually leaves out
each section's `title` (10 of 12 test replies), fails its checks twice, and the exhibit is the rule's: the agent's
log says `0 sections` and `by the rule`. So `make agent-gemini` puts the curator alone on Gemini 3.8 Flash. To see
who chose an exhibit, after a brief:

```bash
make k8s-shell
kubectl logs deploy/agent --tail=400 | grep -E 'CURATOR|EXHIBIT'     # "... by the curator", or "... by the rule"
```

That model thinks before it answers, and the thinking counts against the reply's limit. At the curator's usual
16,000 tokens it was still thinking when about half its replies were cut, with no answer (two briefs on GKE, 13
December 2026). So with `LLM_PROVIDER=openai` the curator's reply may be 32,000 tokens (`OPENAI_CURATOR_MAX_TOKENS`,
in [services/agent/src/llm.py](../../services/agent/src/llm.py)): on one brief's request, 5 of 5 replies were
complete, after 8,500 to 26,600 tokens of thinking and 58 to 146 s. The largest used 29,200 of the 32,000: raise the
setting if the log shows `answered without submit_exhibit`. What did not work: a thinking budget in tokens (this
model ignores it), and a low thinking level (`OPENAI_CURATOR_EFFORT=low`: in real briefs the calls took 2.5 to 4
minutes and two of four replies picked the wrong number of paintings). A brief costs about $0.15 to $0.30: the
lenses on Flash-Lite (250,000 to 470,000 tokens in), the curator 5 to 12 cents (3.8 Flash: about $0.75 per million
tokens in, $3.75 out, thinking billed as output, until 31 December 2026).

## Review the code

| File | What it does |
| --- | --- |
| `Dockerfile`, `shell.sh` | the tools container: kind, kubectl and the Docker CLI at pinned versions, on the laptop's Docker |
| `kind.yaml` | the laptop cluster: three nodes, `localhost:3100` mapped to the page, `data/` mounted into the workers |
| `base/api.yaml` | the API: its settings, CPU and memory, probes, the rolling update, and the claim on the data volume |
| `base/agent.yaml` | the agents: one copy, fake lenses by default, the key from a Secret |
| `base/frontend.yaml` | nginx and the page, and where it sends `/api` and `/agent` |
| `hpa.yaml` | the autoscaler: 1 to 3 API pods at 70% CPU |
| `kind/` | what the laptop needs on top: `data/` as the data volume, local images, the page's port |
| `scripts/create-cluster-kind.sh` | creates the cluster and installs metrics-server |
| `scripts/deploy-kind.sh` | builds the images, `kind load`s them into the workers, applies `kind/` |
| `scripts/load.sh` | the load: searches, any number, any number at a time, at any address |
| `scripts/scale-demo.sh` | the scaling demonstration: by hand up and down, then the autoscaler under load, every command logged |
| `scripts/setup-gke.sh` | once per project: the APIs, the registry, the address, what the nodes' account may do |
| `pulumi/` | the GKE cluster as code: the network and Cloud NAT, the cluster and its nodes, the bucket's read grant |
| `scripts/create-cluster-gke.sh`, `delete-cluster-gke.sh` | `pulumi up`, and the teardown in the right order (workloads, load balancer, cluster) |
| `gke/` | what GKE needs on top: the bucket as the data volume, the API's identity, the Gateway |
| `scripts/deploy-gke.sh` | builds and pushes the images, pins them by digest in a generated overlay, applies `gke/`, waits for the address to answer |
| `scripts/gcp-login.sh` | read by the GKE scripts: the settings from `.env` and your Google login (in CI, the deploy account's key) |
| `scripts/setup-ci.sh` | once per project: the `github-deployer` account CD deploys as, its roles and its key |
| `../../.github/workflows/deploy-app.yml` | CD: `/deploy-app` on `main` runs CI, then `make gke-deploy` on GitHub's runner |

Three things to notice in `base/api.yaml`:

- There is no `replicas`: the Deployment starts at one pod and `kubectl scale` or the autoscaler owns the number
  after that, so a later `kubectl apply` does not undo a scale-out.
- The readiness probe keeps a pod out of the Service until it has loaded CLIP, bge and the vectors. A pod
  that is still loading gets no requests.
- The data is a claim (`polyhistor-data`), not a path. Each cluster puts its own volume behind it, so the files in
  `base/` are the same on the laptop and on GKE.

## Known limits

- **One agent pod.** An exhibit job lives in the agent process's memory (`services/agent/src/jobs.py`), and the
  page polls for it. A second copy would not know the first one's jobs. Scaling the agents means moving jobs to a
  shared store (Redis) first. Updating the agent pod drops the jobs in progress; the page then says to generate again.
- **nginx and names.** nginx looks the API and the agents up itself, per request, without the cluster's search
  domains, so `base/frontend.yaml` gives it complete names (`api.polyhistor.svc.cluster.local`): the namespace is
  part of them.
- **A large API image.** 6 GB, because the models are inside it. A new node pulls it before its first API pod
  starts.
- **HTTP only on GKE.** The Gateway answers on an address, not a name: HTTPS needs a domain and a certificate.
- **A fixed number of nodes.** Three, as in the course's example. Pods scale; nodes do not (no cluster
  autoscaler), so three API pods is the ceiling the autoscaler is given.
- **Your own login on a laptop, a key in CI.** On a laptop the scripts act as the person who runs them, with that
  person's rights. CD acts as `github-deployer`, with fewer (push images, update the workloads), through a key in a
  repository secret, as in the course's templates. Workload Identity Federation would remove the key; it needs
  `google-github-actions/auth` in the workflow and a pool in the project.
