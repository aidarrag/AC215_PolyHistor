#!/usr/bin/env bash
# Keep the API busy: combined searches through the page's nginx, each one a CLIP and a bge model call on an API
# pod's CPU, which is what kubectl top and the autoscaler see. They never call Claude, so they cost nothing.
#   scripts/load.sh 300 8                               300 searches, 8 at a time, on kind   (make kind-load)
#   scripts/load.sh 300 8 http://<your GKE address>     the same on GKE
set -euo pipefail
requests="${1:?How many requests?}"
parallel="${2:-8}"
page="${3:-http://localhost:3100}"
queries=("a rainy street with umbrellas" "a steam train in a railway station" "flowers floating on a pond"
    "a small bedroom with a bed and two chairs" "the modern city at night" "a quiet landscape with a river"
    "a portrait of a woman in a blue dress" "ships in a harbour at dusk")

results=$(mktemp)
trap 'rm -f "${results}"' EXIT

echo "Sending ${requests} searches to ${page}/api/search, ${parallel} at a time..."
start=${SECONDS}
for i in $(seq "${requests}"); do
    printf '{"query": "%s", "mode": "combined", "top_k": 10}\n' "${queries[$((i % ${#queries[@]}))]}"
done | xargs -P "${parallel}" -d '\n' -I{} \
    curl -s -o /dev/null -m 60 -w '%{http_code} %{time_total}\n' -X POST "${page}/api/search" \
    -H 'Content-Type: application/json' --data '{}' \
    >"${results}" || true # a failed request is counted below, not a reason to stop
seconds=$((SECONDS - start))

ok=$(awk '$1 == 200' "${results}" | wc -l)
failed=$((requests - ok))
p95=$(awk '$1 == 200 { print $2 }' "${results}" | sort -n | awk '{ t[NR] = $1 } END { print NR ? t[int(NR * 0.95 + 0.5)] : "-" }')
echo "${ok} of ${requests} OK in ${seconds} s, 95% within ${p95} s"
if ((failed > 0)); then
    echo "Failed:"
    awk '$1 != 200 { print "  HTTP " $1 }' "${results}" | sort | uniq -c
fi
echo "requests=${requests} ok=${ok} failed=${failed} seconds=${seconds} p95=${p95}"
((failed == 0))
