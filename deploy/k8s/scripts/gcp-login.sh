#!/usr/bin/env bash
# Sourced by the GKE scripts, inside the tools container: the settings from .env, and a login as the deployer.
# After it: gcloud, kubectl, docker push and Pulumi all act as the deployer's service account, whose key
# setup-gke.sh saved as ../secrets/deployment.json (mounted at /secrets). Nothing is logged in on the laptop itself.

commit="${GIT_COMMIT:-unknown}"
# GCP_PROJECT, GCP_REGION, GCS_BUCKET, DATA_VERSION, TAGS_VERSION and AR_REPO, read from .env as the Cloud Run
# scripts read them
# shellcheck source=../../env.sh
source /repo/deploy/env.sh
export GIT_COMMIT="${commit}" # env.sh asks git, which this container does not have: keep what shell.sh passed
export GCP_ZONE="${GCP_ZONE:-${GCP_REGION}-a}"
export CLUSTER=polyhistor-cluster
export ADDRESS=polyhistor-gateway-ip # the page's fixed address, reserved by setup-gke.sh
export CONTEXT="gke_${GCP_PROJECT}_${GCP_ZONE}_${CLUSTER}"

DEPLOY_KEY="${DEPLOY_KEY:-/secrets/deployment.json}"
if [[ ! -f "${DEPLOY_KEY}" ]]; then
    echo "The deployer's key is missing (${DEPLOY_KEY}, which is ../secrets/deployment.json beside the repo)." >&2
    echo "Someone who administers ${GCP_PROJECT} creates it once with: make gke-setup" >&2
    exit 1
fi
# The key is what Pulumi and kubectl read; gcloud and docker push need the account activated as well
export GOOGLE_APPLICATION_CREDENTIALS="${DEPLOY_KEY}"
export GOOGLE_PROJECT="${GCP_PROJECT}" GOOGLE_REGION="${GCP_REGION}" GOOGLE_ZONE="${GCP_ZONE}"
gcloud auth activate-service-account --key-file "${DEPLOY_KEY}" --quiet 2>/dev/null
gcloud config set project "${GCP_PROJECT}" --quiet 2>/dev/null

# kubectl on the GKE cluster: always this context, never whatever kubectl last pointed at (the laptop's, say)
gke_credentials() {
    gcloud container clusters get-credentials "${CLUSTER}" --zone "${GCP_ZONE}" --project "${GCP_PROJECT}" 2>/dev/null
}

# Pulumi remembers what it made in a bucket (gs://<project>-pulumi-state), so anyone with the key, and CI, see the
# same cluster. Leaves the shell in pulumi/, on the stack "dev".
pulumi_login() {
    local state="gs://${GCP_PROJECT}-pulumi-state"
    if ! gcloud storage buckets describe "${state}" >/dev/null 2>&1; then
        gcloud storage buckets create "${state}" --location "${GCP_REGION}" --uniform-bucket-level-access
    fi
    pulumi login "${state}"
    cd /repo/deploy/k8s/pulumi || exit 1
    pulumi stack select dev --create
}
