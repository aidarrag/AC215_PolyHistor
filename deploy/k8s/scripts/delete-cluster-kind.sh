#!/usr/bin/env bash
# Delete the laptop cluster and free its CPU and memory. data/ and the images on the laptop are not touched.
#   deploy/k8s/shell.sh scripts/delete-cluster-kind.sh        (make kind-down)
set -euo pipefail
kind delete cluster --name polyhistor
