#!/usr/bin/env bash
# Build the page's image (nginx) for Cloud Run, push it, deploy it as the public entry point, and check that it
# reaches the API and the agents. Re-run after every change to services/frontend, or after the API or the agents
# get a new URL (they don't on a redeploy: a Cloud Run URL is per service).
#
#   make deploy-frontend                              build + push + deploy + smoke test
#   deploy/cloudrun-deploy-frontend.sh --no-build     deploy the image already tagged with this commit
#
# What the service gets, and why:
#   API_UPSTREAM and AGENT_UPSTREAM: the two deployed services' URLs, read from Cloud Run. nginx.conf.template
#     renders them at container start, exactly as compose does with http://api:8000 and http://agent:8000
#   RESOLVER=169.254.169.254: nginx looks the upstreams up per request; in compose that is Docker's DNS
#     (127.0.0.11), on Cloud Run it is the metadata server
#   Direct VPC egress (--network/--subnet/--vpc-egress all-traffic) when the agents' ingress is internal: the
#     page's requests to the agents then come from inside the VPC, which is what the agents accept. Needs Private
#     Google Access on the subnet (make cloud-setup-app). With a --public agent the page needs no VPC.
#   --port 80: the nginx image listens on 80; public (--allow-unauthenticated): this is the app's front door
#   --timeout 600 so a long POST /agent/exhibits through nginx is not cut by Cloud Run before nginx's own 600 s
#   256 MiB, up to 2 instances: static files and proxying

source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
cd "$REPO_ROOT"
BUILD=1
for arg in "$@"; do
  case "$arg" in
    --no-build) BUILD=0 ;;
    *) echo "unknown option $arg (use --no-build)"; exit 2 ;;
  esac
done
IMAGE="$AR_REPO/frontend:$GIT_COMMIT"

API_URL="$(service_url "$API_SERVICE")"
AGENT_URL="$(service_url "$AGENT_SERVICE")"
[ -n "$API_URL" ] || { echo "$API_SERVICE is not deployed: run make deploy-api first"; exit 1; }
[ -n "$AGENT_URL" ] || { echo "$AGENT_SERVICE is not deployed: run make deploy-agent first"; exit 1; }
AGENT_INGRESS="$(gcloud run services describe "$AGENT_SERVICE" --region "$GCP_REGION" --project "$GCP_PROJECT" \
  --format='value(metadata.annotations."run.googleapis.com/ingress")' 2>/dev/null || echo all)"
VPC=()
if [ "${AGENT_INGRESS:-all}" != all ]; then
  VPC=(--network default --subnet default --vpc-egress all-traffic)
fi

if [ "$BUILD" = 1 ]; then
  say "1/3 build $IMAGE for linux/amd64 and push"
  docker buildx inspect multi-arch >/dev/null 2>&1 || docker buildx create --use --name multi-arch >/dev/null
  docker buildx use multi-arch
  docker buildx build --platform linux/amd64 -f services/frontend/Dockerfile -t "$IMAGE" --push .
else
  say "1/3 build skipped; deploying $IMAGE"
fi

say "2/3 deploy $FRONTEND_SERVICE in $GCP_REGION (/api -> $API_URL, /agent -> $AGENT_URL, agents' ingress ${AGENT_INGRESS:-all})"
gcloud run deploy "$FRONTEND_SERVICE" --image "$IMAGE" --region "$GCP_REGION" --project "$GCP_PROJECT" \
  --service-account "$FRONTEND_SA" ${VPC[@]+"${VPC[@]}"} \
  --set-env-vars "API_UPSTREAM=$API_URL,AGENT_UPSTREAM=$AGENT_URL,RESOLVER=169.254.169.254" \
  --port 80 --memory 256Mi --cpu 1 --timeout 600 --concurrency 80 --max-instances 2 \
  --ingress all --allow-unauthenticated --quiet

URL="$(service_url "$FRONTEND_SERVICE")"
say "3/3 smoke test $URL (the page, then the API and the agents through it)"
curl -sS --max-time 30 "$URL/" | grep -q "<title>PolyHistor" && echo "page: ok"
echo -n "api through the page: "; curl -sS --max-time 120 "$URL/api/health" | python3 -c 'import json,sys; h=json.load(sys.stdin); print(h["status"], h.get("catalog_size"), "paintings")'
echo -n "agents through the page: "; curl -sS --max-time 60 "$URL/agent/health" | python3 -c 'import json,sys; h=json.load(sys.stdin); print(h["status"], "lenses", h["lenses"], "fake", h["fake_lenses"])'
say "The app: $URL"
echo "Delete all three when the demo is over: make undeploy-app (the images and the data stay)"
