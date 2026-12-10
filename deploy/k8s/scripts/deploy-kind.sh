#!/usr/bin/env bash
# Build the three images, copy them into the kind cluster's nodes and start PolyHistor. Run it through the tools
# container, after create-cluster-kind.sh:
#   deploy/k8s/shell.sh scripts/deploy-kind.sh              (make kind-deploy)   fake lenses: no key, no cost
#   REAL=1 deploy/k8s/shell.sh scripts/deploy-kind.sh       (make kind-deploy REAL=1)   real lenses: the key from
#                                                           .env goes into a Secret, and each brief spends credits
# Run it again after a code change: it rebuilds, reloads and replaces the pods one at a time.
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."
cluster=polyhistor
tag=local
version=data-v2 # the DATA_VERSION in base/api.yaml
k() { kubectl --context "kind-${cluster}" -n polyhistor "$@"; }

# The API's pods search the text index in memory (CHROMA_MODE=embedded), from the vectors index-text saved
for needed in "processed/${version}/artworks.parquet" "indexes/${version}/images/index_meta.json" \
    "indexes/${version}/text/embeddings.npy"; do
    if [[ ! -e "/repo/data/${needed}" ]]; then
        echo "data/${needed} is missing: the API's pods need ${version} on this laptop. Run make pull-data." >&2
        exit 1
    fi
done

# image <name>: build services/<name>/Dockerfile for this laptop and copy it into the two workers, where the pods
# run. No registry here. The API's image is large (the models are baked in), so the first load takes a few minutes.
workers=$(kind get nodes --name "${cluster}" | grep -v control-plane | paste -sd, -)
image() {
    echo "=== ${1}: build, then load into ${workers}"
    docker build --quiet -f "/repo/services/${1}/Dockerfile" -t "polyhistor-${1}:${tag}" /repo
    kind load docker-image "polyhistor-${1}:${tag}" --name "${cluster}" --nodes "${workers}"
}
image api
image agent
image frontend

k apply -f base/namespace.yaml

# The Anthropic key: only with REAL=1, straight from .env into a Secret, never printed
if [[ "${REAL:-}" == 1 ]]; then
    keyfile=$(mktemp)
    trap 'rm -f "${keyfile}"' EXIT
    grep -E '^ANTHROPIC_API_KEY=.+' /repo/.env >"${keyfile}" 2>/dev/null || {
        echo "REAL=1 needs ANTHROPIC_API_KEY in .env" >&2
        exit 1
    }
    k create secret generic anthropic --from-env-file="${keyfile}" --dry-run=client -o yaml | k apply -f -
fi

# What the manifests leave to the deploy: the commit (shown by /health), and real lenses instead of fake ones
settings=(--from-literal=GIT_COMMIT="${GIT_COMMIT:-unknown}")
if [[ "${REAL:-}" == 1 ]]; then settings+=(--from-literal=AGENT_FAKE=0); fi
k create configmap deploy-settings "${settings[@]}" --dry-run=client -o yaml | k apply -f -

redeploy=$(k get deployment api -o name 2>/dev/null || true)
k apply -k kind
if [[ -n "${redeploy}" ]]; then
    # Pick up the rebuilt images and the settings above (pods read a ConfigMap only when they start)
    k rollout restart deployment/api deployment/agent deployment/frontend
fi

# Each API pod loads CLIP, bge and the vectors before it is ready
for deployment in frontend agent api; do
    k rollout status "deployment/${deployment}" --timeout=420s
done

cat <<MSG

Deployed to kind-${cluster}: http://localhost:3100   ($([[ "${REAL:-}" == 1 ]] && echo "real lenses" || echo "fake lenses"))
  Look:    kubectl get pods -o wide        kubectl top pods
  Scale:   kubectl scale deployment api --replicas=3
  Load:    scripts/load.sh 300 8           (searches only: no Claude call, no cost)
MSG
