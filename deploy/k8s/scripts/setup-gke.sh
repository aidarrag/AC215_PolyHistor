#!/usr/bin/env bash
# One-time Google Cloud setup for the GKE deployment: what outlives a cluster. Idempotent, like
# deploy/cloudrun-setup.sh: every step checks or tolerates "already exists", so run it again to repair.
# Run it through the tools container, logged in (gcloud auth application-default login, on the laptop) as someone
# who may change the project's access: Owner, or Editor with Project IAM Admin. GCP_PROJECT is in .env.
#   deploy/k8s/shell.sh scripts/setup-gke.sh        (make gke-setup)
#
#   1. enables the APIs the cluster uses
#   2. the Artifact Registry repository for our images (the one the Cloud Run scripts use)
#   3. reserves the page's address, so the URL stays the same when the cluster is deleted and created again
#   4. the nodes' service account (gke-nodes): it may pull our images and write logs and metrics, nothing else
# Nothing here costs money by itself except the address while no cluster uses it (about $0.01 an hour).
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."
source scripts/gcp-login.sh
g() { gcloud --project "${GCP_PROJECT}" "$@"; }

err="$(mktemp)"
trap 'rm -f "${err}"' EXIT
# retry <command...>: a just-created account takes a few seconds to be known everywhere, and a binding that names
# it answers "does not exist" until then. Up to six tries, ten seconds apart.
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

say "1/4 APIs (project ${GCP_PROJECT})"
g services enable compute.googleapis.com container.googleapis.com artifactregistry.googleapis.com \
    iam.googleapis.com cloudresourcemanager.googleapis.com storage.googleapis.com

say "2/4 Artifact Registry repository ${AR_REPO}"
if g artifacts repositories describe polyhistor --location="${GCP_REGION}" >/dev/null 2>&1; then
    echo "already exists"
else
    g artifacts repositories create polyhistor --repository-format=docker --location="${GCP_REGION}" \
        --description="PolyHistor service images"
fi

say "3/4 the page's address (${ADDRESS})"
if ! g compute addresses describe "${ADDRESS}" --global >/dev/null 2>&1; then
    g compute addresses create "${ADDRESS}" --global --description="PolyHistor on GKE: the Gateway's address"
fi
echo "http://$(g compute addresses describe "${ADDRESS}" --global --format='value(address)')"

say "4/4 the nodes' service account ${NODE_SA}"
if g iam service-accounts describe "${NODE_SA}" >/dev/null 2>&1; then
    echo "already exists"
else
    g iam service-accounts create "${NODE_SA%%@*}" --display-name="GKE nodes"
fi
# has <role>: the nodes' account already has this role on the project
has() {
    [[ -n "$(g projects get-iam-policy "${GCP_PROJECT}" --flatten='bindings[].members' --format='value(bindings.role)' \
        --filter="bindings.role=${1} AND bindings.members=serviceAccount:${NODE_SA}")" ]]
}
# Logs and metrics, and pulling images. Both on the project, which is what Project IAM Admin may change (the
# repository's own access list takes an Owner). A role already there is left alone: nothing is rewritten.
for role in roles/container.defaultNodeServiceAccount roles/artifactregistry.reader; do
    if ! has "${role}"; then
        retry g projects add-iam-policy-binding "${GCP_PROJECT}" --member="serviceAccount:${NODE_SA}" \
            --role="${role}" --condition=None
    fi
    echo "  ${role}"
done

# The data the pods will mount: not made here (make release-data publishes it), only checked
release="gs://${GCS_BUCKET}/releases/${DATA_VERSION}"
if ! gcloud storage ls "${release}/" >/dev/null 2>&1; then
    echo
    echo "Note: ${release} is not there, or you cannot read it. The API's pods mount it."
    echo "      In a project of your own: gcloud storage buckets create gs://<a name> --project ${GCP_PROJECT} \\"
    echo "        --location ${GCP_REGION} --uniform-bucket-level-access, set GCS_BUCKET in .env, then make release-data."
elif [[ -z "$(g storage buckets list --filter="name=${GCS_BUCKET}" --format='value(name)' 2>/dev/null)" ]]; then
    echo
    echo "Note: gs://${GCS_BUCKET} is in another project. make gke-up lets the API's pods read it, which needs"
    echo "      Storage Admin on that bucket: ask its owner."
fi

say "Done. Next: make gke-up (the cluster, about 12 minutes), then make gke-deploy."
