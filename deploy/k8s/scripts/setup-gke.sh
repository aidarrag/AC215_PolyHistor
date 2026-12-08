#!/usr/bin/env bash
# One-time Google Cloud setup for the GKE deployment: what outlives a cluster, and who may create one. Idempotent,
# like deploy/cloudrun-setup.sh: every step checks or tolerates "already exists", so run it again to repair.
# Run it on your laptop (not in the tools container), with gcloud logged in as someone who administers the project
# (Owner), and GCP_PROJECT in .env:
#   deploy/k8s/scripts/setup-gke.sh        (make gke-setup)
#
#   1. enables the APIs the cluster uses
#   2. the Artifact Registry repository for our images (the one the Cloud Run scripts use)
#   3. reserves the page's address, so the URL stays the same when the cluster is deleted and created again
#   4. the nodes' service account: it may pull our images and write logs and metrics, nothing else
#   5. the deployer's service account: what Pulumi, kubectl and the image pushes act as
#   6. the deployer's key, saved as ../secrets/deployment.json (beside the repo, never in it)
# Nothing here costs money by itself except the address while no cluster uses it (about $0.01 an hour).
# Whoever has the key can deploy: keep it out of git and out of chat. CI gets it as a GitHub Actions secret.

source "$(dirname "${BASH_SOURCE[0]}")/../../env.sh"
ACCOUNT="$(gcloud config get-value account 2>/dev/null)"
[ -n "$ACCOUNT" ] || { echo "Not signed in: run gcloud auth login first"; exit 1; }
g() { gcloud --project "$GCP_PROJECT" "$@"; } # every call names the project: your gcloud default is left alone

DEPLOY_SA="polyhistor-deploy@$GCP_PROJECT.iam.gserviceaccount.com"
NODE_SA="polyhistor-gke-nodes@$GCP_PROJECT.iam.gserviceaccount.com"
ADDRESS=polyhistor-gateway-ip
SECRETS="${SECRETS_DIR:-$REPO_ROOT/../secrets}"
KEY="$SECRETS/deployment.json"
ERR="$(mktemp)"
trap 'rm -f "$ERR"' EXIT

# account <name> <display name>: create the service account unless it exists
account() {
  if g iam service-accounts describe "$1@$GCP_PROJECT.iam.gserviceaccount.com" >/dev/null 2>&1; then
    echo "already exists"
  else
    g iam service-accounts create "$1" --display-name="$2"
  fi
}
# retry <command...>: a just-created account takes a few seconds to be known everywhere, and a binding that names
# it answers "does not exist" until then. Up to six tries, ten seconds apart.
retry() {
  local attempt
  for attempt in 1 2 3 4 5 6; do
    if "$@" >/dev/null 2>"$ERR"; then return 0; fi
    [ "$attempt" = 6 ] || { echo "  waiting for the new account to propagate (attempt $attempt)..."; sleep 10; }
  done
  cat "$ERR"; exit 1
}
# grant <service account> <role>...: project roles for a service account
grant() {
  local sa="$1" role; shift
  for role in "$@"; do
    retry g projects add-iam-policy-binding "$GCP_PROJECT" --member="serviceAccount:$sa" --role="$role" --condition=None
    echo "  $role"
  done
}

say "1/6 APIs (project $GCP_PROJECT, as $ACCOUNT)"
g services enable compute.googleapis.com container.googleapis.com artifactregistry.googleapis.com \
  iam.googleapis.com cloudresourcemanager.googleapis.com storage.googleapis.com

say "2/6 Artifact Registry repository $AR_REPO"
if g artifacts repositories describe polyhistor --location="$GCP_REGION" >/dev/null 2>&1; then
  echo "already exists"
else
  g artifacts repositories create polyhistor --repository-format=docker --location="$GCP_REGION" \
    --description="PolyHistor service images"
fi

say "3/6 the page's address ($ADDRESS)"
if ! g compute addresses describe "$ADDRESS" --global >/dev/null 2>&1; then
  g compute addresses create "$ADDRESS" --global --description="PolyHistor on GKE: the Gateway's address"
fi
echo "http://$(g compute addresses describe "$ADDRESS" --global --format='value(address)')"

say "4/6 the nodes' service account $NODE_SA"
account polyhistor-gke-nodes "PolyHistor GKE nodes"
grant "$NODE_SA" roles/container.defaultNodeServiceAccount roles/artifactregistry.reader

say "5/6 the deployer's service account $DEPLOY_SA"
account polyhistor-deploy "PolyHistor deployer (Pulumi, kubectl, image pushes)"
# The course's roles for its deployment account, less two it only needs to create accounts and repositories (this
# script made ours): the network and the address, the cluster, image pushes, Pulumi's state bucket and the data
# bucket's read grant
grant "$DEPLOY_SA" roles/compute.admin roles/container.admin roles/artifactregistry.writer roles/storage.admin
# ... and it may put the nodes' account, and only that one, on the nodes it creates
retry g iam service-accounts add-iam-policy-binding "$NODE_SA" --member="serviceAccount:$DEPLOY_SA" \
  --role=roles/iam.serviceAccountUser
echo "  roles/iam.serviceAccountUser on the nodes' account"

say "6/6 the deployer's key $KEY"
if [ -f "$KEY" ]; then
  echo "already there (kept). To replace it, delete the file and run this again."
else
  mkdir -p "$SECRETS"
  g iam service-accounts keys create "$KEY" --iam-account="$DEPLOY_SA"
  chmod 600 "$KEY"
fi

# The data the pods will mount: not made here (make release-data publishes it), only checked
RELEASE="gs://$GCS_BUCKET/releases/$DATA_VERSION"
if ! gcloud storage ls "$RELEASE/" >/dev/null 2>&1; then
  echo
  echo "Note: $RELEASE is not there, or $ACCOUNT cannot read it. The API's pods mount it."
  echo "      In a project of your own: gcloud storage buckets create gs://<a name> --project $GCP_PROJECT \\"
  echo "        --location $GCP_REGION --uniform-bucket-level-access, set GCS_BUCKET in .env, then make release-data."
elif [ -z "$(g storage buckets list --filter="name=$GCS_BUCKET" --format='value(name)' 2>/dev/null)" ]; then
  echo
  echo "Note: gs://$GCS_BUCKET is in another project. Its owner must give $DEPLOY_SA"
  echo "      roles/storage.admin on that bucket, so that make gke-up can let the API's pods read it."
fi

say "Done. Next: make gke-up (the cluster, about 12 minutes), then make gke-deploy."
