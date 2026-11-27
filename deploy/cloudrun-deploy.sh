#!/usr/bin/env bash
# Build the API image for Cloud Run, push it, deploy it, and check it answers. Re-run after every code change.
#
#   make deploy-api                     build + push + deploy + smoke test
#   deploy/cloudrun-deploy.sh --no-build   deploy the image already tagged $IMAGE_TAG (after a Cloud Build, say)
#   deploy/cloudrun-deploy.sh --warm       keep one instance up (--min-instances 1) for a demo; --cold puts it back
#
# The Mac builds arm64 images; Cloud Run runs amd64, so the build is `docker buildx --platform linux/amd64`
# (the tutorials' docker-build-push.sh recipe). The tag carries the data version and the commit, so a running
# service says what it serves. The first build is slow (torch and the model weights); later ones reuse the layers.
#
# What the service gets:
#   the bucket mounted read-only at /bucket; DATA_DIR pointing at this version's release inside it
#   CHROMA_MODE=embedded: the saved text vectors searched in memory (there is no ChromaDB container here)
#   --port 8000: the image's uvicorn listens on 8000 (Cloud Run's default is 8080; without this the start-up probe
#     waits for a port nobody answers on and the revision fails). --cpu-boost: extra CPU during start-up only, so
#     loading the two models and the text vectors fits comfortably in Cloud Run's start-up window.
#   4 GiB and 2 CPUs for CLIP and bge in memory; a 2-minute request timeout; 8 concurrent requests per instance
#   scale to zero by default (a cold start is 10-20 s: models and vectors into memory); public invoker access
#   LOG_FORMAT=json so every step line becomes a structured entry in Cloud Logging

source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
cd "$REPO_ROOT"
BUILD=1; MIN_INSTANCES=""
for arg in "$@"; do
  case "$arg" in
    --no-build) BUILD=0 ;;
    --warm) MIN_INSTANCES=1 ;;
    --cold) MIN_INSTANCES=0 ;;
    *) echo "unknown option $arg (use --no-build, --warm, --cold)"; exit 2 ;;
  esac
done
IMAGE="$AR_REPO/api:$IMAGE_TAG"

if [ "$BUILD" = 1 ]; then
  say "1/3 build $IMAGE for linux/amd64 and push"
  docker buildx inspect multi-arch >/dev/null 2>&1 || docker buildx create --use --name multi-arch >/dev/null
  docker buildx use multi-arch
  docker buildx build --platform linux/amd64 -f services/api/Dockerfile -t "$IMAGE" --push .
else
  say "1/3 build skipped; deploying $IMAGE"
fi

say "2/3 deploy $API_SERVICE in $GCP_REGION"
gcloud run deploy "$API_SERVICE" --image "$IMAGE" --region "$GCP_REGION" --project "$GCP_PROJECT" \
  --service-account "$RUNTIME_SA" \
  --add-volume "name=data,type=cloud-storage,bucket=$GCS_BUCKET,readonly=true" \
  --add-volume-mount "volume=data,mount-path=/bucket" \
  --set-env-vars "DATA_DIR=/bucket/releases/$DATA_VERSION,DATA_VERSION=$DATA_VERSION,TAGS_VERSION=$TAGS_VERSION,CHROMA_MODE=embedded,LOG_FORMAT=json,GIT_COMMIT=$GIT_COMMIT,CLIP_MODEL=${CLIP_MODEL:-ViT-B-32/laion2b_s34b_b79k},TEXT_EMBEDDING_MODEL=${TEXT_EMBEDDING_MODEL:-BAAI/bge-base-en-v1.5}" \
  --port 8000 --memory 4Gi --cpu 2 --cpu-boost --timeout 120 --concurrency 8 --allow-unauthenticated \
  ${MIN_INSTANCES:+--min-instances "$MIN_INSTANCES"} --quiet

URL="$(gcloud run services describe "$API_SERVICE" --region "$GCP_REGION" --project "$GCP_PROJECT" --format='value(status.url)')"
say "3/3 smoke test $URL (the first call is the cold start)"
time curl -sS --max-time 120 "$URL/health" | python3 -m json.tool
curl -sS --max-time 60 -X POST "$URL/search" -H 'content-type: application/json' \
  -d '{"query":"crowds on a boulevard at night","mode":"combined","top_k":3}' \
  | python3 -c 'import json,sys; r=json.load(sys.stdin); print("search ->", [(x["artwork_id"], x["score"]) for x in r])'
say "Deployed. Logs: gcloud run services logs read $API_SERVICE --region $GCP_REGION --limit 50"
echo "Tests against it: API_URL=$URL make test-api-live"
