#!/usr/bin/env bash
# Build the agent image for Cloud Run, push it, deploy it next to the API. Re-run after every code change.
#
#   make deploy-agent                          build + push + deploy (fake lenses, reachable only from the page)
#   deploy/cloudrun-deploy-agent.sh --no-build    deploy the image already tagged with this commit
#   deploy/cloudrun-deploy-agent.sh --real        the lenses and the curator run for real (spends Claude credits)
#   deploy/cloudrun-deploy-agent.sh --public      reachable from the internet (a smoke test on its URL; demos)
#
# What the service gets, and why:
#   API_URL: the deployed API's URL, read from Cloud Run, so the tools search the same catalog the page shows
#   AGENT_FAKE=1 unless --real: a public page must not spend credits by default (every brief is one Opus call)
#   ANTHROPIC_API_KEY from Secret Manager (--set-secrets), never from an env var or the image; only when the
#     secret exists (make cloud-setup-app) and only its agents' account may read it
#   --ingress internal: the service answers only requests from inside the project's VPC, which is how the page
#     reaches it (Direct VPC egress, cloudrun-deploy-frontend.sh); nobody on the internet can call it. It still
#     needs --allow-unauthenticated because nginx cannot mint an identity token; the network is the gate.
#     (The README's MS3 note: "the agent service stays behind IAM when it moves to the cloud": this is the Cloud Run
#     way to say it. --public opens it, for a smoke test or a demo; delete it afterwards.)
#   --max-instances 1 and --no-cpu-throttling: exhibit jobs live in the process's memory (src/jobs.py) and run
#     between the page's polls; a second instance would answer "no such job", and a throttled CPU would only
#     advance the job while a poll is being served. Scale to zero still applies when nobody polls.
#   --timeout 600: POST /exhibits (the one-request route) can take minutes; the job routes answer at once
#   1 GiB, 1 CPU: no models here; the lenses' images are shrunk with PIL and the rest is HTTP
#   LOG_FORMAT=json so every step line is a structured entry in Cloud Logging, like the API's

source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
cd "$REPO_ROOT"
BUILD=1; FAKE=1; INGRESS=internal
for arg in "$@"; do
  case "$arg" in
    --no-build) BUILD=0 ;;
    --real) FAKE=0 ;;
    --public) INGRESS=all ;;
    *) echo "unknown option $arg (use --no-build, --real, --public)"; exit 2 ;;
  esac
done
IMAGE="$AR_REPO/agent:$GIT_COMMIT"

API_URL="$(service_url "$API_SERVICE")"
[ -n "$API_URL" ] || { echo "$API_SERVICE is not deployed: run make deploy-api first (the tools need its URL)"; exit 1; }

SECRETS=()
if gcloud secrets describe "$ANTHROPIC_SECRET" --project "$GCP_PROJECT" >/dev/null 2>&1; then
  SECRETS=(--set-secrets "ANTHROPIC_API_KEY=$ANTHROPIC_SECRET:latest")
elif [ "$FAKE" = 0 ]; then
  echo "--real needs the secret $ANTHROPIC_SECRET: put ANTHROPIC_API_KEY in .env and run make cloud-setup-app"; exit 1
else
  echo "no secret $ANTHROPIC_SECRET: deploying with fake lenses only"
fi

if [ "$BUILD" = 1 ]; then
  say "1/3 build $IMAGE for linux/amd64 and push"
  docker buildx inspect multi-arch >/dev/null 2>&1 || docker buildx create --use --name multi-arch >/dev/null
  docker buildx use multi-arch
  docker buildx build --platform linux/amd64 -f services/agent/Dockerfile -t "$IMAGE" --push .
else
  say "1/3 build skipped; deploying $IMAGE"
fi

say "2/3 deploy $AGENT_SERVICE in $GCP_REGION (ingress $INGRESS, AGENT_FAKE=$FAKE, tools -> $API_URL)"
gcloud run deploy "$AGENT_SERVICE" --image "$IMAGE" --region "$GCP_REGION" --project "$GCP_PROJECT" \
  --service-account "$AGENT_SA" ${SECRETS[@]+"${SECRETS[@]}"} \
  --set-env-vars "API_URL=$API_URL,AGENT_FAKE=$FAKE,AGENT_MODEL=${AGENT_MODEL:-claude-haiku-5-5},AGENT_EFFORT=${AGENT_EFFORT:-high},AGENT_CURATOR_MODEL=${AGENT_CURATOR_MODEL:-claude-opus-5-5},AGENT_WEB_SEARCH=${AGENT_WEB_SEARCH:-0},LOG_FORMAT=json,GIT_COMMIT=$GIT_COMMIT" \
  --port 8000 --memory 1Gi --cpu 1 --no-cpu-throttling --timeout 600 --concurrency 20 \
  --min-instances 0 --max-instances 1 --ingress "$INGRESS" --allow-unauthenticated --quiet

URL="$(service_url "$AGENT_SERVICE")"
if [ "$INGRESS" = all ]; then
  say "3/3 smoke test $URL"
  curl -sS --max-time 60 "$URL/health" | python3 -m json.tool
else
  say "3/3 $URL answers only from inside the VPC: test it through the page after make deploy-frontend"
  echo "(curl $URL/health from here is expected to fail with 404; that is the ingress working)"
fi
say "Deployed. Logs: gcloud run services logs read $AGENT_SERVICE --region $GCP_REGION --limit 50"
