#!/usr/bin/env bash
# Which model the deployed agents call: Anthropic as deployed, or Gemini on Vertex AI for testing without Anthropic
# credits (pay per token: Gemini 3.5 Flash-Lite is about $0.30 per million tokens in, $2.50 out; a brief is cents).
# Run it through the tools container, after make gke-up and a deploy that includes services/agent/src/openai_compat.py:
#   deploy/k8s/shell.sh scripts/llm.sh <command>          (the make targets below)
#
#   gemini-setup   once: turn on the Vertex AI API and let the agent pod's identity call it (make gemini-setup)
#   gemini         the agents call Gemini on Vertex AI; every lens real (make agent-gemini). GEMINI_MODEL picks the
#                  lenses' model (default google/gemini-3.5-flash-lite), GEMINI_CURATOR_MODEL the curator's (default
#                  google/gemini-3.8-flash: on Flash-Lite the curator's answer usually leaves out the sections'
#                  titles and the exhibit falls back to the rule)
#   anthropic      back to Anthropic, as deployed: the settings from the deploy (make agent-anthropic)
#   status         what the agents call now (make llm-status)
#
# "gemini" sets variables on the agent Deployment itself (kubectl set env), which win over its ConfigMaps and survive
# the next deploy; "anthropic" removes them. The switch replaces the agent pod: a brief in progress is lost. The pod
# signs in to Vertex AI as itself (Workload Identity, OPENAI_API_KEY=metadata): no key anywhere. Owner: Sasha.
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."
source scripts/gcp-login.sh
gke_credentials || { echo "No cluster ${CLUSTER}: make gke-up first" >&2; exit 1; }
k() { kubectl --context "${CONTEXT}" -n polyhistor "$@"; }
g() { gcloud --project "${GCP_PROJECT}" "$@"; }

GEMINI_MODEL="${GEMINI_MODEL:-google/gemini-3.5-flash-lite}"
GEMINI_CURATOR_MODEL="${GEMINI_CURATOR_MODEL:-google/gemini-3.8-flash}"
CURATOR_ATTEMPTS="${CURATOR_ATTEMPTS:-4}"   # submissions before the rule takes over: a retry fixes what it was told about
VERTEX_URL="https://aiplatform.googleapis.com/v1/projects/${GCP_PROJECT}/locations/global/endpoints/openapi"
# The agent pod's identity, as the bucket binding names the API's (api-identity.yaml): the namespace's default
# ServiceAccount, through Workload Identity. Looked up only by gemini-setup: the project-number lookup goes to Cloud
# Resource Manager, whose shared per-minute quota for gcloud logins can run out (a 429), and nothing else needs it.
agent_principal() {
    local number
    number="$(g projects describe "${GCP_PROJECT}" --format='value(projectNumber)')"
    echo "principal://iam.googleapis.com/projects/${number}/locations/global/workloadIdentityPools/${GCP_PROJECT}.svc.id.goog/subject/ns/polyhistor/sa/default"
}

case "${1:-}" in
gemini-setup)
    say "Vertex AI for the agents (project ${GCP_PROJECT})"
    g services enable aiplatform.googleapis.com
    g projects add-iam-policy-binding "${GCP_PROJECT}" --member="$(agent_principal)" --role=roles/aiplatform.user \
        --condition=None >/dev/null
    echo "The agent pod's identity may call Vertex AI (roles/aiplatform.user). Next: make agent-gemini"
    ;;
gemini)
    k set env deployment/agent LLM_PROVIDER=openai OPENAI_BASE_URL="${VERTEX_URL}" OPENAI_API_KEY=metadata \
        AGENT_MODEL="${GEMINI_MODEL}" AGENT_CURATOR_MODEL="${GEMINI_CURATOR_MODEL}" AGENT_CURATOR_ATTEMPTS="${CURATOR_ATTEMPTS}" \
        AGENT_FAKE=0 >/dev/null
    k rollout status deployment/agent --timeout=180s
    echo "The lenses now call ${GEMINI_MODEL} and the curator ${GEMINI_CURATOR_MODEL}, on Vertex AI (every lens real; no"
    echo "Anthropic credits)."
    echo "Check: curl -s http://<the app's address>/agent/health"
    ;;
anthropic)
    k set env deployment/agent LLM_PROVIDER- OPENAI_BASE_URL- OPENAI_API_KEY- AGENT_MODEL- AGENT_CURATOR_MODEL- AGENT_CURATOR_ATTEMPTS- \
        AGENT_FAKE- >/dev/null
    k rollout status deployment/agent --timeout=180s
    echo "The agents are back on the deploy's settings (Anthropic; fake lenses unless the deploy said REAL=1)."
    ;;
status)
    say "what the agents call"
    k get deployment agent -o jsonpath='{range .spec.template.spec.containers[0].env[*]}{.name}={.value}{"\n"}{end}' |
        grep -E '^(LLM_PROVIDER|OPENAI_BASE_URL|AGENT_MODEL|AGENT_CURATOR_MODEL|AGENT_CURATOR_ATTEMPTS|AGENT_FAKE)=' ||
        echo "the deploy's settings (Anthropic)"
    k get pods -l app=agent
    ;;
*)
    sed -n '2,16p' "${BASH_SOURCE[0]}"
    exit 1
    ;;
esac
