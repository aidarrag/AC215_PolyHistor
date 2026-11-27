#!/usr/bin/env bash
# Capture the deployed app as Cloud Run describes it, for the milestone evidence folder. Re-run any time; the
# files are overwritten. Needs gcloud auth login and the services deployed (make deploy-app).
#
#   make cloud-evidence                 (or: bash deploy/evidence.sh [reports/ms4/cloudrun])
#
# Writes, under the folder given (default reports/ms4/cloudrun):
#   services.txt                 the three services, their URLs and last deployer
#   <service>.txt                each service as `gcloud run services describe` prints it: image tag, env vars,
#                                secret and volume mounts, memory/CPU, ingress, instances, the runtime account
#   <service>-logs.txt           the last 100 log lines of each service
#   smoke.txt                    the page, /api/health and /agent/health through the page's URL, with timings

source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
cd "$REPO_ROOT"
OUT="${1:-reports/ms4/cloudrun}"
mkdir -p "$OUT"

say "services in $GCP_REGION -> $OUT/services.txt"
gcloud run services list --region "$GCP_REGION" --project "$GCP_PROJECT" > "$OUT/services.txt"
cat "$OUT/services.txt"

for s in "$API_SERVICE" "$AGENT_SERVICE" "$FRONTEND_SERVICE"; do
  if [ -z "$(service_url "$s")" ]; then
    echo "$s: not deployed, skipped"; continue
  fi
  say "$s -> $OUT/$s.txt, $OUT/$s-logs.txt"
  gcloud run services describe "$s" --region "$GCP_REGION" --project "$GCP_PROJECT" > "$OUT/$s.txt"
  gcloud run services logs read "$s" --region "$GCP_REGION" --project "$GCP_PROJECT" --limit 100 > "$OUT/$s-logs.txt" 2>&1 || true
done

APP="$(service_url "$FRONTEND_SERVICE")"
if [ -n "$APP" ]; then
  say "smoke test through $APP -> $OUT/smoke.txt"
  {
    echo "# $(date -u +%Y-%m-%dT%H:%MZ) · $APP"
    for path in / /api/health /agent/health /api/images/20684.jpg; do
      curl -sS -o /dev/null --max-time 120 -w "$path  %{http_code}  %{size_download} bytes  %{time_total}s\n" "$APP$path"
    done
    echo; echo "# /api/health"; curl -sS --max-time 120 "$APP/api/health"; echo
    echo; echo "# /agent/health"; curl -sS --max-time 60 "$APP/agent/health"; echo
  } | tee "$OUT/smoke.txt"
fi
say "Done: ls $OUT"
