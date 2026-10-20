# data-versioning

DVC with Google Cloud Storage, in a container. Owner: Alex. Not part of `make run` (compose profile `tools`).

| Command | Runs | Does |
| --- | --- | --- |
| `make pull-data` | `dvc_tool pull` | downloads what the committed `.dvc` files point to |
| `make push-data` | `dvc_tool push` | `dvc add` the raw snapshot, `processed/<v>/` and any built index; `dvc push`; prints the git commands |
| `make data-status` | `dvc_tool status` | compares local data with the bucket |

Remote: `gs://polyhistor-215-project-data/dvc_store` (`.dvc/config`). Credentials, first found: a service-account key at `../secrets/gcp-key.json`; your `gcloud auth application-default login`; on a GCP VM, the VM's service account. All are mounted read-only; nothing is stored in the image.

## Run it

Needs credentials for the bucket: `gcloud auth application-default login` once on a laptop, a key at `../secrets/gcp-key.json`, or a GCP VM's service account.

```bash
make pull-data       # = docker compose run --rm data-versioning pull
make push-data       # = docker compose run --rm data-versioning push   (needs write access)
make data-status     # = docker compose run --rm data-versioning status
```

No Python tests: it is a shell script around DVC. `make data-status` checks that local data and the bucket agree.
