#!/usr/bin/env bash
# The deployment tools container (deploy/k8s/Dockerfile): a shell in it, or one command.
#   deploy/k8s/shell.sh                                   a shell, for kubectl by hand
#   deploy/k8s/shell.sh scripts/create-cluster-kind.sh    one script (what the make targets do)
# Docker is the only thing the laptop needs: kind, kubectl, gcloud and Pulumi are in the container.
#   --network host   kind's kubeconfig points at 127.0.0.1 on the Docker host, and the page is on localhost:3100
#   the Docker socket   kind's nodes, and the image builds, run on the laptop's Docker
#   HOST_REPO        this repo's path on the laptop: kind mounts <repo>/data into its nodes by that path
#   /gcp/login.json  your Google login, read-only, for GKE: gcloud, kubectl, docker push and Pulumi act as you
# The first run builds the tools image, which takes a few minutes.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
IMAGE=polyhistor-deploy-tools

docker build --quiet -t "$IMAGE" -f "$HERE/Dockerfile" "$HERE" >/dev/null
mkdir -p "$HERE/.local" # both clusters' credentials (kubeconfig), git-ignored, so they outlive the container

tty=()
if [ -t 0 ] && [ -t 1 ]; then tty=(-it); fi

# GKE only: your Google login, the file `gcloud auth application-default login` writes on the laptop (in CI, a
# service account's key named by GOOGLE_APPLICATION_CREDENTIALS). Without it the laptop cluster still works.
gcp=()
YOURS="${CLOUDSDK_CONFIG:-$HOME/.config/gcloud}/application_default_credentials.json"
LOGIN="${GOOGLE_APPLICATION_CREDENTIALS:-$YOURS}"
# A terminal that loaded .env (VS Code and Cursor do, with python.terminal.useEnvFile) has compose's value in that
# variable: /secrets/gcp-key.json, a path inside compose's containers. Not a file on this machine, so not a login.
if [ ! -f "$LOGIN" ] && [ -f "$YOURS" ]; then
  echo "GOOGLE_APPLICATION_CREDENTIALS=$LOGIN is not a file on this machine: using your gcloud login" >&2
  LOGIN="$YOURS"
fi
if [ -f "$LOGIN" ]; then
  gcp=(-v "$LOGIN":/gcp/login.json:ro -e GOOGLE_APPLICATION_CREDENTIALS=/gcp/login.json)
fi
# Settings the scripts take: passed on when set in your shell (the GKE scripts read the rest from .env)
for name in REAL NO_BUILD GCP_PROJECT GCP_REGION GCP_ZONE GCS_BUCKET DATA_VERSION TAGS_VERSION GKE_NODES GKE_MACHINE \
  ANTHROPIC_API_KEY GEMINI_MODEL GEMINI_CURATOR_MODEL CURATOR_ATTEMPTS; do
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
