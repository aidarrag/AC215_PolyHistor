#!/usr/bin/env bash
# Create the GKE cluster with Pulumi (pulumi/): a network with Cloud NAT, a zonal cluster and three e2-standard-2
# nodes, with Workload Identity, the Cloud Storage FUSE driver and the Gateway API. About 12 minutes. Run it through
# the tools container, after setup-gke.sh:
#   deploy/k8s/shell.sh scripts/create-cluster-gke.sh                    (make gke-up)
#   GKE_NODES=2 GKE_MACHINE=e2-standard-4 make gke-up                    other nodes
# Run it again and nothing changes: Pulumi records what it made. The cluster costs money while it exists
# (about $0.25 an hour with the load balancer): delete it with delete-cluster-gke.sh when you are done.
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."
source scripts/gcp-login.sh

pulumi_login
pulumi up --stack dev --yes --non-interactive

gke_credentials
kubectl config set-context "${CONTEXT}" --namespace=polyhistor >/dev/null
kubectl --context "${CONTEXT}" get nodes -o wide

cat <<MSG

The cluster ${CLUSTER} is up in ${GCP_ZONE} (project ${GCP_PROJECT}), and kubectl points at it.
  Next:    make gke-deploy            build and push the images, start the app, print its address
  Delete:  make gke-down              the cluster costs money while it exists
MSG
