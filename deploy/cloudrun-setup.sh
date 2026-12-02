#!/usr/bin/env bash
# One-time project setup for running the API on Cloud Run (Lecture 14, Parts 2-3, applied to PolyHistor).
# Idempotent: every step checks or tolerates "already exists", so re-running it is safe and is the way to
# repair a half-done setup. Needs: gcloud installed and `gcloud auth login` as someone who can administer the project.
#
#   make cloud-setup        (or: deploy/cloudrun-setup.sh)
#
# What it does, in the lecture's order:
#   1. enables the APIs the deployment uses
#   2. creates the Artifact Registry repository the images are pushed to, and lets Docker push to it
#   3. creates the API's runtime service account and gives it exactly one role: read the data bucket
#   4. gives your own account the deployer roles (Cloud Run Admin, Artifact Registry Writer, Service Account User)
# Nothing here deploys anything: see cloudrun-deploy.sh.

source "$(dirname "${BASH_SOURCE[0]}")/env.sh"  # load shared project variables from env.sh
ACCOUNT="$(gcloud config get-value account 2>/dev/null)"  # capture the currently signed-in gcloud account
[ -n "$ACCOUNT" ] || { echo "Not signed in: run gcloud auth login first"; exit 1; }  # abort if no account is signed in
gcloud config set project "$GCP_PROJECT" >/dev/null  # make this project the default for later gcloud calls

say "1/4 APIs (project $GCP_PROJECT)"  # print step 1 heading
gcloud services enable run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com \
  iam.googleapis.com storage.googleapis.com  # enable Cloud Run, Artifact Registry, Cloud Build, IAM and Storage APIs

say "2/4 Artifact Registry repository $AR_REPO"  # print step 2 heading
if ! gcloud artifacts repositories describe polyhistor --location="$GCP_REGION" >/dev/null 2>&1; then  # check if the repo exists
  gcloud artifacts repositories create polyhistor --repository-format=docker --location="$GCP_REGION" \
    --description="PolyHistor service images"  # create the Docker image repository
else  # repository already exists
  echo "already exists"  # report that nothing was created
fi  # end repository check
gcloud auth configure-docker "$GCP_REGION-docker.pkg.dev" --quiet  # let Docker authenticate to the regional registry host

say "3/4 runtime service account $RUNTIME_SA (reads the bucket, nothing else)"  # print step 3 heading
if ! gcloud iam service-accounts describe "$RUNTIME_SA" >/dev/null 2>&1; then  # check if the runtime account exists
  gcloud iam service-accounts create polyhistor-api --display-name="PolyHistor API runtime"  # create the runtime service account
else  # service account already exists
  echo "already exists"  # report that nothing was created
fi  # end service account check
# A just-created account takes a few seconds to become visible to the Storage API, which then answers "does not
# exist" to the binding below. Retry up to six times, ten seconds apart, before giving up.
for attempt in 1 2 3 4 5 6; do  # up to one minute of waiting
  if gcloud storage buckets add-iam-policy-binding "gs://$GCS_BUCKET" \
       --member="serviceAccount:$RUNTIME_SA" --role=roles/storage.objectViewer >/dev/null 2>/tmp/polyhistor-iam.err; then  # grant read-only access to the data bucket
    echo "roles/storage.objectViewer on gs://$GCS_BUCKET"; break  # granted: confirm and leave the loop
  elif [ "$attempt" = 6 ]; then  # last attempt also failed
    cat /tmp/polyhistor-iam.err; exit 1  # show gcloud's error and stop
  else  # not visible yet
    echo "waiting for the new service account to propagate (attempt $attempt)..."; sleep 10  # wait and try again
  fi  # end attempt outcome
done  # end retry loop

say "4/4 deployer roles for $ACCOUNT"  # print step 4 heading
for ROLE in roles/run.admin roles/artifactregistry.writer roles/iam.serviceAccountUser; do  # loop over the three deployer roles
  gcloud projects add-iam-policy-binding "$GCP_PROJECT" --member="user:$ACCOUNT" --role="$ROLE" >/dev/null \
    && echo "$ROLE" || echo "$ROLE: could not grant (ask the project owner to run this step)"  # grant role to your account and report result
done  # end deployer role loop

say "Done. Next: make release-data (once per data version), then make deploy-api."  # print next-steps message
