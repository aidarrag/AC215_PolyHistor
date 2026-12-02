#!/usr/bin/env bash
# One-time project setup for running the agents and the page on Cloud Run next to the API (MS4). Idempotent, like
# cloudrun-setup.sh, which must have run first (APIs, the registry, the API's account, your deployer roles).
#
#   make cloud-setup-app        (or: deploy/cloudrun-setup-app.sh)
#
# What it does:
#   1. enables Secret Manager (the Anthropic key) and Compute (the VPC the page uses to reach the private agents)
#   2. creates the agents' runtime service account and the page's; the page's gets no role at all
#   3. puts ANTHROPIC_API_KEY from .env into a Secret Manager secret and lets only the agents' account read it.
#      Re-running with a new key in .env adds a new version; the agents read "latest" at their next deploy.
#      The key never goes into an image or a gcloud command line as an env var (Lecture 10/14: secrets out of git
#      and out of images).
#   4. turns on Private Google Access on the region's default subnet: the page calls the agents through the VPC
#      (Direct VPC egress), which is what makes the agents' internal-only ingress accept the page's requests

source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
cd "$REPO_ROOT"
gcloud config set project "$GCP_PROJECT" >/dev/null

say "1/4 APIs"
gcloud services enable secretmanager.googleapis.com compute.googleapis.com

say "2/4 runtime service accounts"
for NAME in polyhistor-agent polyhistor-frontend; do
  if gcloud iam service-accounts describe "$NAME@$GCP_PROJECT.iam.gserviceaccount.com" >/dev/null 2>&1; then
    echo "$NAME: already exists"
  else
    gcloud iam service-accounts create "$NAME" --display-name="PolyHistor $NAME runtime"
  fi
done

say "3/4 the Anthropic key as the secret $ANTHROPIC_SECRET"
if [ -z "${ANTHROPIC_API_KEY:-}" ]; then
  echo "ANTHROPIC_API_KEY is empty in .env: no secret created. The agents will deploy with AGENT_FAKE=1 only."
else
  if gcloud secrets describe "$ANTHROPIC_SECRET" >/dev/null 2>&1; then
    echo "adding a new version"
  else
    gcloud secrets create "$ANTHROPIC_SECRET" --replication-policy=automatic
  fi
  printf '%s' "$ANTHROPIC_API_KEY" | gcloud secrets versions add "$ANTHROPIC_SECRET" --data-file=-
  # Only the agents' account may read it; the API's and the page's accounts cannot
  for attempt in 1 2 3 4 5 6; do
    if gcloud secrets add-iam-policy-binding "$ANTHROPIC_SECRET" --member="serviceAccount:$AGENT_SA" \
         --role=roles/secretmanager.secretAccessor >/dev/null 2>/tmp/polyhistor-secret.err; then
      echo "roles/secretmanager.secretAccessor on $ANTHROPIC_SECRET for $AGENT_SA"; break
    elif [ "$attempt" = 6 ]; then
      cat /tmp/polyhistor-secret.err; exit 1
    else
      echo "waiting for the new service account to propagate (attempt $attempt)..."; sleep 10
    fi
  done
fi

say "4/4 Private Google Access on the default subnet in $GCP_REGION (the page -> the agents, inside the VPC)"
gcloud compute networks subnets update default --region "$GCP_REGION" --enable-private-ip-google-access >/dev/null \
  && echo "enabled" || echo "could not update the default subnet: deploy the agents with --public instead (see deploy/README.md)"

say "Done. Next: make deploy-api (if not already), make deploy-agent, make deploy-frontend (or make deploy-app for all three)."
