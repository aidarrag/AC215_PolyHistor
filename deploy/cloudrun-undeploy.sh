#!/usr/bin/env bash
# Delete the deployed services (the page, the agents, the API), in that order so nothing is left pointing at a
# service that is gone. Images in Artifact Registry, the data release in the bucket and the secret stay: bringing
# the app back is make deploy-api / deploy-agent / deploy-frontend with --no-build (about a minute each).
#
#   make undeploy-app                        all three
#   deploy/cloudrun-undeploy.sh frontend     one of: frontend, agent, api

source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
WHICH=("$@"); [ "${#WHICH[@]}" -gt 0 ] || WHICH=(frontend agent api)
for name in "${WHICH[@]}"; do
  case "$name" in
    frontend) SERVICE="$FRONTEND_SERVICE" ;;
    agent) SERVICE="$AGENT_SERVICE" ;;
    api) SERVICE="$API_SERVICE" ;;
    *) echo "unknown service $name (frontend, agent, api)"; exit 2 ;;
  esac
  if [ -n "$(service_url "$SERVICE")" ]; then
    say "deleting $SERVICE"
    gcloud run services delete "$SERVICE" --region "$GCP_REGION" --project "$GCP_PROJECT" --quiet
  else
    echo "$SERVICE: not deployed"
  fi
done
