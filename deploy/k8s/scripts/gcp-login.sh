#!/usr/bin/env bash
# Sourced by the GKE scripts, inside the tools container: the settings from .env, and your Google login.
# After it: gcloud, kubectl, docker push and Pulumi all act as you, from the file that
#   gcloud auth application-default login
# wrote on the laptop (shell.sh mounts it read-only as /gcp/login.json). No key is created for this. In CI the same
# variable names a service account's key, and everything below works the same way.

commit="${GIT_COMMIT:-unknown}"
login="${GOOGLE_APPLICATION_CREDENTIALS:-}" # what shell.sh mounted; .env has another value of its own, for compose
# GCP_PROJECT, GCP_REGION, GCS_BUCKET, DATA_VERSION, TAGS_VERSION and AR_REPO, read from .env as the Cloud Run
# scripts read them
# shellcheck source=../../env.sh
source /repo/deploy/env.sh
export GIT_COMMIT="${commit}" # env.sh asks git, which this container does not have: keep what shell.sh passed
export GCP_ZONE="${GCP_ZONE:-${GCP_REGION}-a}"
export CLUSTER=polyhistor-cluster
export ADDRESS=polyhistor-gateway-ip # the page's fixed address, reserved by setup-gke.sh
export NODE_SA="gke-nodes@${GCP_PROJECT}.iam.gserviceaccount.com" # what the nodes run as (setup-gke.sh)
export CONTEXT="gke_${GCP_PROJECT}_${GCP_ZONE}_${CLUSTER}"

if [[ ! -f "${login}" ]]; then
    echo "Not logged in to Google Cloud. On the laptop, once:  gcloud auth application-default login" >&2
    exit 1
fi
# Pulumi and kubectl read the login file itself, and these three names for where to work
export GOOGLE_APPLICATION_CREDENTIALS="${login}"
export GOOGLE_PROJECT="${GCP_PROJECT}" GOOGLE_REGION="${GCP_REGION}" GOOGLE_ZONE="${GCP_ZONE}"
export CLOUDSDK_CORE_PROJECT="${GCP_PROJECT}"

# gcloud (and docker push, in deploy-gke.sh) work with a token made from that login. It lasts an hour: a script
# calls this again before a step that follows a long wait.
gcp_token() {
    local token
    unset CLOUDSDK_AUTH_ACCESS_TOKEN
    if ! token="$(gcloud auth application-default print-access-token 2>/dev/null)" || [[ -z "${token}" ]]; then
        echo "The Google login no longer works. On the laptop:  gcloud auth application-default login" >&2
        exit 1
    fi
    export CLOUDSDK_AUTH_ACCESS_TOKEN="${token}"
}
gcp_token

# kubectl on the GKE cluster: always this context, never whatever kubectl last pointed at (the laptop's, say).
# get-credentials writes the context afresh each time, so the namespace a plain kubectl uses is set after it.
gke_credentials() {
    gcloud container clusters get-credentials "${CLUSTER}" --zone "${GCP_ZONE}" --project "${GCP_PROJECT}" \
        2>/dev/null || return 1
    kubectl config set-context "${CONTEXT}" --namespace=polyhistor >/dev/null
}

# Pulumi remembers what it made in a bucket (gs://<project>-pulumi-state), so a teammate, and CI, see the same
# cluster. Leaves the shell in pulumi/, on the stack "dev".
pulumi_login() {
    local state="gs://${GCP_PROJECT}-pulumi-state"
    if ! gcloud storage buckets describe "${state}" >/dev/null 2>&1; then
        gcloud storage buckets create "${state}" --location "${GCP_REGION}" --uniform-bucket-level-access
    fi
    pulumi login "${state}"
    cd /repo/deploy/k8s/pulumi || exit 1
    pulumi stack select dev --create
}
