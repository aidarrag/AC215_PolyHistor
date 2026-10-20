# data-versioning

DVC with Google Cloud Storage, in a container. Owner: Alex. Not part of `make run` (compose profile `tools`).

| Command | Runs | Does |
| --- | --- | --- |
| `make pull-data` | `dvc_tool pull` | makes `data/` match the committed `.dvc` pointers: downloads what's missing, replaces anything edited by hand (`--force`); `make run` runs it first every time |
| `make push-data` | `dvc_tool push` | `dvc add` the raw snapshot, `processed/<v>/` and any built index; `dvc push`; prints the git commands |
| `make data-status` | `dvc_tool status` | compares local data with the bucket |

Remote: `gs://polyhistor-215-project-data/dvc_store` (`.dvc/config`). Credentials are mounted read-only at run time and never stored in the image.

## Run it

Needs credentials for the bucket: `gcloud auth application-default login` once on a laptop, a key at `../secrets/gcp-key.json`, or a GCP VM's service account.

```bash
make pull-data       # = docker compose run --rm data-versioning pull
make push-data       # = docker compose run --rm data-versioning push   (needs write access)
make data-status     # = docker compose run --rm data-versioning status
```

No Python tests: it is a shell script around DVC. `make data-status` checks that local data and the bucket agree.
