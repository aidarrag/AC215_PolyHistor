#!/usr/bin/env bash
# One-time setup for continuous deployment (.github/workflows/deploy-app.yml): the account GitHub Actions deploys as,
# and its key. Idempotent like setup-gke.sh: run it again to repair the roles; it makes a new key only when the
# saved one is gone. Run it through the tools container, logged in as someone who may change the project's access
# (Owner, or Editor with Project IAM Admin and Service Account Key Admin), after make gke-setup:
#   deploy/k8s/shell.sh scripts/setup-ci.sh        (make gke-ci-setup)
#
#   1. the service account github-deployer
#   2. what it may do, and nothing more: push images, update the workloads in the cluster, read the page's
#      address, and read the data release that deploy-gke.sh checks before deploying. It cannot create or delete
#      the cluster, change anyone's access, or read the Anthropic key.
#   3. a key for it, in deploy/k8s/.local/github-deployer.json (git-ignored), for the repository secret
#      GOOGLE_APPLICATION_CREDENTIALS. The course's templates deploy with a key the same way. Treat it as a
#      password: once it is in GitHub, delete the file.
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."
source scripts/gcp-login.sh
g() { gcloud --project "${GCP_PROJECT}" "$@"; }

DEPLOYER="github-deployer@${GCP_PROJECT}.iam.gserviceaccount.com"
KEY_FILE=.local/github-deployer.json

err="$(mktemp)"
trap 'rm -f "${err}"' EXIT
# retry <command...>: a just-created account takes a few seconds to be known everywhere (as in setup-gke.sh)
retry() {
    local attempt
    for attempt in 1 2 3 4 5 6; do
        if "$@" >/dev/null 2>"${err}"; then return 0; fi
        [[ "${attempt}" == 6 ]] || {
            echo "  waiting for the new account to propagate (attempt ${attempt})..."
            sleep 10
        }
    done
    cat "${err}"
    exit 1
}

say "1/3 the deploy account ${DEPLOYER}"
if g iam service-accounts describe "${DEPLOYER}" >/dev/null 2>&1; then
    echo "already exists"
else
    g iam service-accounts create github-deployer --display-name="GitHub Actions: deploys PolyHistor to GKE"
fi

say "2/3 what it may do"
#   artifactregistry.writer   push the three images (and read their digests)
#   container.developer       get the cluster's credentials and apply the workloads (no cluster create or delete,
#                             no RBAC)
#   compute.networkViewer     read the page's fixed address, to wait for it to answer
for role in roles/artifactregistry.writer roles/container.developer roles/compute.networkViewer; do
    retry g projects add-iam-policy-binding "${GCP_PROJECT}" --member="serviceAccount:${DEPLOYER}" \
        --role="${role}" --condition=None
    echo "  ${role}"
done
#   storage.objectViewer on the data bucket only: deploy-gke.sh checks the release is there before deploying
retry gcloud storage buckets add-iam-policy-binding "gs://${GCS_BUCKET}" --member="serviceAccount:${DEPLOYER}" \
    --role=roles/storage.objectViewer
echo "  roles/storage.objectViewer on gs://${GCS_BUCKET}"

say "3/3 its key"
if [[ -f "${KEY_FILE}" ]]; then
    echo "${KEY_FILE} is already here (delete it and run this again for a new key)"
elif ! g iam service-accounts keys create "${KEY_FILE}" --iam-account="${DEPLOYER}" 2>"${err}"; then
    cat "${err}"
    echo "No key: the project may forbid keys (the organization policy iam.disableServiceAccountKeyCreation)." >&2
    echo "Then GitHub must sign in with Workload Identity Federation (google-github-actions/auth) instead." >&2
    exit 1
fi

say "Done. On the laptop, as a repository admin (Settings > Secrets and variables > Actions):"
cat <<MSG
  gh secret set GOOGLE_APPLICATION_CREDENTIALS < deploy/k8s/${KEY_FILE}
  gh variable set GCP_PROJECT --body ${GCP_PROJECT}
  rm deploy/k8s/${KEY_FILE}
Optional, for real lenses on every deploy (briefs spend credits):
  gh secret set ANTHROPIC_API_KEY             (paste the key)
  gh variable set REAL_LENSES --body 1
Then a commit on main with /deploy-app in its message deploys it (or Actions > Deploy app > Run workflow).
MSG
