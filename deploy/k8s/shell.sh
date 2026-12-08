#!/usr/bin/env bash
# The deployment tools container (deploy/k8s/Dockerfile): a shell in it, or one command.
#   deploy/k8s/shell.sh                                   a shell, for kubectl by hand
#   deploy/k8s/shell.sh scripts/create-cluster-kind.sh    one script (what the make targets do)
# Docker is the only thing the laptop needs: kind, kubectl, gcloud and Pulumi are in the container.
#   --network host   kind's kubeconfig points at 127.0.0.1 on the Docker host, and the page is on localhost:3100
#   the Docker socket   kind's nodes, and the image builds, run on the laptop's Docker
#   HOST_REPO        this repo's path on the laptop: kind mounts <repo>/data into its nodes by that path
#   /secrets         ../secrets beside the repo, read-only: the deployer's key for GKE (scripts/setup-gke.sh)
# The first run builds the tools image, which takes a few minutes.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
IMAGE=polyhistor-deploy-tools

docker build --quiet -t "$IMAGE" -f "$HERE/Dockerfile" "$HERE" >/dev/null
mkdir -p "$HERE/.local" # both clusters' credentials (kubeconfig), git-ignored, so they outlive the container

tty=()
if [ -t 0 ] && [ -t 1 ]; then tty=(-it); fi

# GKE only: the deployer's key. With it in place kubectl can log in to GKE in any shell here; without it the
# laptop cluster still works.
gcp=()
SECRETS="${SECRETS_DIR:-$REPO/../secrets}"
if [ -f "$SECRETS/deployment.json" ]; then
  gcp=(-v "$(cd "$SECRETS" && pwd)":/secrets:ro -e GOOGLE_APPLICATION_CREDENTIALS=/secrets/deployment.json)
fi
# Settings the scripts take: passed on when set in your shell (the GKE scripts read the rest from .env)
for name in REAL NO_BUILD GCP_PROJECT GCP_REGION GCP_ZONE GCS_BUCKET DATA_VERSION TAGS_VERSION GKE_NODES GKE_MACHINE \
  ANTHROPIC_API_KEY; do
  if [ -n "${!name:-}" ]; then gcp+=(-e "$name"); fi
done

exec docker run --rm ${tty[@]+"${tty[@]}"} \
  --network host \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -v "$REPO":/repo \
  -w /repo/deploy/k8s \
  -e HOST_REPO="$REPO" \
  -e KUBECONFIG=/repo/deploy/k8s/.local/kubeconfig \
  -e CLOUDSDK_CONTAINER_USE_APPLICATION_DEFAULT_CREDENTIALS=true \
  -e GIT_COMMIT="$(git -C "$REPO" rev-parse --short HEAD 2>/dev/null || echo unknown)" \
  ${gcp[@]+"${gcp[@]}"} \
  "$IMAGE" "$@"
