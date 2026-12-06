#!/usr/bin/env bash
# The scaling demonstration as one script: scale the API up and down by hand, then let the autoscaler do it under
# load. Every command is printed with the time before it runs, so the output is the record of what happened.
#   scripts/scale-demo.sh | tee /repo/reports/ms5/k8s/kind-scaling.log         on kind, about 6 minutes
#   scripts/scale-demo.sh http://<your GKE address> | tee ...                  the same on GKE
# It works on kubectl's current cluster and namespace, and sends searches only (no Claude call, no cost).
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."
page="${1:-http://localhost:3100}"

note() { printf '\n\n##### %s\n' "$*"; }
run() {
    printf '\n[%s] $ %s\n' "$(date -u +%H:%M:%S)" "$*"
    "$@"
}
api_pods() { kubectl get deployment api -o jsonpath='{.status.readyReplicas}'; }

echo "PolyHistor scaling demonstration, $(date -u '+%Y-%m-%d %H:%M UTC')"
echo "cluster: $(kubectl config current-context) · page: ${page} · commit: ${GIT_COMMIT:-unknown}"
run kubectl get nodes

note "1. Where we start: one API pod"
kubectl delete hpa api --ignore-not-found >/dev/null
run kubectl scale deployment api --replicas=1
run kubectl rollout status deployment/api --timeout=300s
run kubectl get deployments,pods -o wide
run scripts/load.sh 300 16 "${page}" || true

note "2. Scale up by hand: three API pods"
run kubectl scale deployment api --replicas=3
run kubectl rollout status deployment/api --timeout=300s
run kubectl get pods -l app=api -o wide
run scripts/load.sh 300 16 "${page}" || true
sleep 20 # metrics-server reads every 15 s
run kubectl top pods -l app=api

note "3. Scale down by hand: one API pod"
run kubectl scale deployment api --replicas=1
run kubectl rollout status deployment/api --timeout=300s
sleep 10 # the two extra pods finish what they were answering, then go
run kubectl get pods -l app=api -o wide

note "4. The autoscaler: 1 to 3 API pods, at 70% of the CPU each pod asked for"
run kubectl apply -f hpa.yaml
echo "waiting for the autoscaler's first CPU reading..."
for _ in $(seq 40); do
    [[ -n "$(kubectl get hpa api -o jsonpath='{.status.currentMetrics[0].resource.current.averageUtilization}' 2>/dev/null)" ]] && break
    sleep 3
done
run kubectl get hpa api

# While the load runs, one line every 15 s: the autoscaler's reading and how many pods are Ready
(while true; do
    printf '[%s]   cpu %s%% of what the pods asked for (target 70%%) · pods wanted: %s · ready: %s\n' \
        "$(date -u +%H:%M:%S)" \
        "$(kubectl get hpa api -o jsonpath='{.status.currentMetrics[0].resource.current.averageUtilization}')" \
        "$(kubectl get hpa api -o jsonpath='{.status.desiredReplicas}')" "$(api_pods)"
    sleep 15
done) &
watcher=$!
trap 'kill "${watcher}" 2>/dev/null || true' EXIT
run scripts/load.sh 1200 16 "${page}" || true
run kubectl get hpa api
run kubectl get pods -l app=api -o wide

note "5. After the load: the autoscaler goes back to one pod by itself"
for _ in $(seq 24); do
    [[ "$(api_pods)" == 1 ]] && break
    sleep 15
done
kill "${watcher}" 2>/dev/null || true
trap - EXIT
sleep 10 # the extra pods finish what they were answering, then go
run kubectl get hpa api
run kubectl get pods -l app=api -o wide
printf '\n[%s] $ kubectl describe hpa api   (its events)\n' "$(date -u +%H:%M:%S)"
kubectl describe hpa api | sed -n '/^Events:/,$p'

note "6. Back to scaling by hand"
run kubectl delete -f hpa.yaml
run kubectl get deployment api
