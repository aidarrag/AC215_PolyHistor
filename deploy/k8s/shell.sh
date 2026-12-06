#!/usr/bin/env bash
# The deployment tools container (deploy/k8s/Dockerfile): a shell in it, or one command.
#   deploy/k8s/shell.sh                                   a shell, for kubectl by hand
#   deploy/k8s/shell.sh scripts/create-cluster-kind.sh    one script (what the make targets do)
# Docker is the only thing the laptop needs: kind and kubectl are in the container.
#   --network host   kind's kubeconfig points at 127.0.0.1 on the Docker host, and the page is on localhost:3100
#   the Docker socket   kind's nodes, and the image builds, run on the laptop's Docker
#   HOST_REPO        this repo's path on the laptop: kind mounts <repo>/data into its nodes by that path
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
IMAGE=polyhistor-deploy-tools

docker build --quiet -t "$IMAGE" -f "$HERE/Dockerfile" "$HERE" >/dev/null
mkdir -p "$HERE/.local" # the cluster's credentials (kubeconfig), git-ignored, so they outlive the container

tty=()
if [ -t 0 ] && [ -t 1 ]; then tty=(-it); fi
exec docker run --rm ${tty[@]+"${tty[@]}"} \
  --network host \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -v "$REPO":/repo \
  -w /repo/deploy/k8s \
  -e HOST_REPO="$REPO" \
  -e KUBECONFIG=/repo/deploy/k8s/.local/kubeconfig \
  -e GIT_COMMIT="$(git -C "$REPO" rev-parse --short HEAD 2>/dev/null || echo unknown)" \
  -e REAL="${REAL:-}" \
  "$IMAGE" "$@"
