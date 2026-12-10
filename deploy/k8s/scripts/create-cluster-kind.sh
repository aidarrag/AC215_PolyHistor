#!/usr/bin/env bash
# Create the laptop cluster and what scaling needs. Run it through the tools container:
#   deploy/k8s/shell.sh scripts/create-cluster-kind.sh        (make kind-up)
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."
cluster=polyhistor
context="kind-${cluster}"
metrics_server=v0.9.1

if [[ -z "${HOST_REPO:-}" ]]; then
    echo "Run this through deploy/k8s/shell.sh: it sets HOST_REPO, the path of this repo on the laptop." >&2
    exit 1
fi
if [[ ! -d /repo/data/processed ]]; then
    echo "data/ has no built version: the API's pods read the catalog and indexes from it. Run make pull-data" \
        "(or make fixture) first." >&2
    exit 1
fi

# kind mounts the laptop's data/ folder into the two workers, by its path on the laptop (not in this container)
sed "s|__HOST_DATA__|${HOST_REPO}/data|" kind.yaml | kind create cluster --name "${cluster}" --config - --wait 180s

# metrics-server measures each pod's CPU and memory, for kubectl top and the autoscaler. kind's kubelets use
# self-signed certificates, which is what --kubelet-insecure-tls is for; GKE has its own and does not need it.
kubectl --context "${context}" apply -f "https://github.com/kubernetes-sigs/metrics-server/releases/download/${metrics_server}/components.yaml"
kubectl --context "${context}" -n kube-system patch deployment metrics-server --type=json \
    -p '[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--kubelet-insecure-tls"}]'
kubectl --context "${context}" -n kube-system rollout status deployment/metrics-server --timeout=180s

# Every kubectl command from here on works on this cluster and namespace
kubectl --context "${context}" apply -f base/namespace.yaml
kubectl config use-context "${context}"
kubectl config set-context --current --namespace=polyhistor

kubectl get nodes
echo
echo "Cluster ${context} is up. Next: deploy/k8s/shell.sh scripts/deploy-kind.sh   (make kind-deploy)"
