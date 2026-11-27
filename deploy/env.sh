#!/usr/bin/env bash
# Shared by the deploy scripts: the settings they need, read from .env at the repo root (the same file compose reads),
# with the defaults that match the team's bucket. Nothing here is a secret. Source it; don't run it.
#
#   GCP_PROJECT       the GCP project that owns the bucket (required: gcloud projects list)
#   GCP_REGION        where the registry and the services live; keep it next to the bucket's (default us-central1)
#   GCS_BUCKET        the data bucket (default polyhistor-215-project-data)
#   DATA_VERSION      the data version the API serves (default data-v1)
#   TAGS_VERSION      the tags folder the API reads (default tags-v2c)
#   API_SERVICE       the API's Cloud Run service name (default polyhistor-api)
#   AGENT_SERVICE     the agents' service name (default polyhistor-agent)
#   FRONTEND_SERVICE  the page's service name (default polyhistor-frontend)
#   ANTHROPIC_SECRET  the Secret Manager secret that holds the Anthropic key for the agents (default anthropic-api-key)

set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [ -f "$REPO_ROOT/.env" ]; then
  # KEY=VALUE lines only; comments and blank lines skipped; values already set in the shell win
  while IFS='=' read -r key value; do
    case "$key" in ''|\#*) continue ;; esac
    key="$(echo "$key" | tr -d '[:space:]')"
    if [ -z "${!key:-}" ]; then export "$key=$value"; fi
  done < <(grep -E '^[A-Za-z_][A-Za-z0-9_]*=' "$REPO_ROOT/.env" || true)
fi

: "${GCP_PROJECT:?Set GCP_PROJECT in .env (the GCP project that owns the bucket: gcloud projects list)}"
export GCP_REGION="${GCP_REGION:-us-central1}"
export GCS_BUCKET="${GCS_BUCKET:-polyhistor-215-project-data}"
export DATA_VERSION="${DATA_VERSION:-data-v1}"
export TAGS_VERSION="${TAGS_VERSION:-tags-v2c}"
export API_SERVICE="${API_SERVICE:-polyhistor-api}"
export AGENT_SERVICE="${AGENT_SERVICE:-polyhistor-agent}"
export FRONTEND_SERVICE="${FRONTEND_SERVICE:-polyhistor-frontend}"
export ANTHROPIC_SECRET="${ANTHROPIC_SECRET:-anthropic-api-key}"

export AR_REPO="$GCP_REGION-docker.pkg.dev/$GCP_PROJECT/polyhistor"
# One runtime service account per service, each with only what that service needs (Lecture 14: the runtime
# identity is what the service may call; public access is who may call it)
export RUNTIME_SA="polyhistor-api@$GCP_PROJECT.iam.gserviceaccount.com"            # reads the bucket
export AGENT_SA="polyhistor-agent@$GCP_PROJECT.iam.gserviceaccount.com"            # reads the Anthropic key secret
export FRONTEND_SA="polyhistor-frontend@$GCP_PROJECT.iam.gserviceaccount.com"      # nothing
export GIT_COMMIT="$(git -C "$REPO_ROOT" rev-parse --short HEAD 2>/dev/null || echo unknown)"
export IMAGE_TAG="${IMAGE_TAG:-$DATA_VERSION-$GIT_COMMIT}"

say() { printf '\033[1m%s\033[0m\n' "$*"; }

# The URL of a deployed service, or nothing if it isn't deployed
service_url() {
  gcloud run services describe "$1" --region "$GCP_REGION" --project "$GCP_PROJECT" --format='value(status.url)' 2>/dev/null || true
}
