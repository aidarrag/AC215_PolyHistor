# Milestone 5 evidence

What each file here shows, against the Milestone 5 requirements. The app was live on GKE at
**http://136.81.125.16** (a reserved address, so the URL survives a rebuilt cluster). How to rebuild it:
[deploy/k8s/README.md](../../deploy/k8s/README.md). The architecture: [docs/design.md](../../docs/design.md), section 3.

| Requirement | Evidence | What to look for |
| --- | --- | --- |
| Deployed on Kubernetes | [k8s/gke-deployed.log](k8s/gke-deployed.log) (Dec 9) | 3 nodes Ready; frontend ×2, api, agent pinned by image digest; the Gateway on the fixed address |
| The current deployment | [k8s/get-all.txt](k8s/get-all.txt), [k8s/api-describe.txt](k8s/api-describe.txt), [k8s/agent-describe.txt](k8s/agent-describe.txt), [k8s/frontend-describe.txt](k8s/frontend-describe.txt) (Dec 14) | pods, Services, the HPA, the Gateway and HTTPRoute; the API's GCS FUSE sidecar (2/2 containers) and its own ServiceAccount; resource requests and limits |
| Scaling | [k8s/gke-scaling.log](k8s/gke-scaling.log) (GKE), [k8s/kind-scaling.log](k8s/kind-scaling.log) (local) | the HorizontalPodAutoscaler adding API pods under `make gke-load`, then scaling back |
| The agents working on the cluster | [k8s/agent-logs.txt](k8s/agent-logs.txt), [k8s/llm-status.txt](k8s/llm-status.txt) (Dec 14) | four lenses on Gemini 3.5 Flash-Lite, the curator on Gemini 3.8 Flash: `CURATOR 3 sections · 10 picks · 6 new pairs` on the first attempt, `EXHIBIT … by the curator`, no `falling back` |
| The page | [k8s/page.jpg](k8s/page.jpg) | the gallery layout on the public address |
| CI with coverage ≥ 70% | GitHub Actions `ci.yml`, required check `CI summary` on `main`; the coverage table in the [README](../../README.md) (section "CI, tests and coverage") | every service's floor is 70 or higher (`COV_FLOOR` and the per-service floors in the `Makefile`) |
| Continuous deployment | `.github/workflows/deploy-app.yml`; [cd/deploy-app-run.txt](cd/deploy-app-run.txt), [cd/deploy-job.log](cd/deploy-job.log) (Dec 15, 00:24 UTC; [the run on GitHub](https://github.com/aidarrag/AC215_PolyHistor/actions/runs/49428752036)) | `/deploy-app` in a merge to `main` (or a manual run) runs CI, then `make gke-deploy` as `github-deployer`. In this run, started by hand on the merge of PR #66: the 15 CI jobs pass, then `Deploy to GKE` builds and pushes the three images, creates everything on an empty cluster and waits for the page (25 minutes in all); afterwards the pods run those images' digests and `/api/health` names the commit |
| Infrastructure as code | `deploy/k8s/pulumi/` | VPC, subnet, Cloud NAT, the cluster and its node pool; state in `gs://ac-215-project-511620-pulumi-state` |

Notes:

- The Dec 14 files were captured after PR #63. The images were built from a working tree that already held that
  code, so `/health` and the image tags name the commit before it (`62e91cd`); the code that ran is the code on `main`.
- The Gemini setting is a testing path (`make agent-gemini`, no Anthropic credits needed). A deploy on its own runs the
  lenses from their fixture (no key, no cost); `REAL=1 make gke-deploy` runs them on Anthropic, as production would.
- The Dec 9 logs are from an earlier cluster (different node names); the cluster is created and destroyed with
  `make gke-up` / `make gke-down`.
