#!/usr/bin/env bash
# Take the GKE cluster down cleanly: delete the workloads first, so GKE removes the Gateway's load balancer and lets
# go of the address, then destroy what Pulumi made (the cluster, its nodes, its network). Destroying the cluster
# with the Gateway still in it can leave parts of the load balancer behind, holding the address and still billing.
# About 15 minutes.
#   deploy/k8s/shell.sh scripts/delete-cluster-gke.sh      (make gke-down)
# What setup-gke.sh made stays: the registry and its images, the bucket, the page's address, the accounts. So
# create-cluster-gke.sh and deploy-gke.sh bring the app back on the same address.
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."
source scripts/gcp-login.sh

ip="$(gcloud compute addresses describe "${ADDRESS}" --global --format='value(address)' 2>/dev/null || true)"
if gke_credentials; then
    kubectl --context "${CONTEXT}" delete namespace polyhistor --ignore-not-found --wait=true --timeout=900s
    kubectl --context "${CONTEXT}" delete persistentvolume polyhistor-data --ignore-not-found
    if [[ -n "${ip}" ]]; then
        echo "Waiting for the load balancer to let go of ${ip}..."
        for _ in $(seq 60); do
            rules="$(gcloud compute forwarding-rules list --global --filter="IPAddress=${ip}" --format='value(name)')"
            [[ -z "${rules}" ]] && break
            sleep 10
        done
        if [[ -n "${rules}" ]]; then
            echo "The load balancer still holds ${ip} (${rules}); not destroying the cluster yet." >&2
            exit 1
        fi
    fi
else
    echo "No cluster ${CLUSTER} to empty; destroying whatever Pulumi still has."
fi

pulumi_login
pulumi destroy --stack dev --yes --non-interactive
kubectl config delete-context "${CONTEXT}" >/dev/null 2>&1 || true
echo "Cluster destroyed. The registry, the bucket and the page's address are kept."
