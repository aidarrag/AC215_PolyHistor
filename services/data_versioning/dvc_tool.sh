#!/usr/bin/env bash
# Data versioning for PolyHistor with DVC + the GCS bucket. Owner: Alex.
#
#   dvc_tool push     version DATA_VERSION (raw sources, processed catalog + images, tags, built indexes) and upload it
#   dvc_tool pull     download everything the committed .dvc files point to (no pipeline rerun, no AIC calls)
#   dvc_tool status   compare the local data with the bucket
#
# Runs in the data-versioning container with the repo mounted at /repo (see docker-compose.yml).
# As in the Lecture 11 tutorial: git tracks code and the small .dvc files, DVC tracks the data, and
# gs://<bucket>/dvc_store is the remote. Git commits and tags happen OUTSIDE the container; `push` prints them.
#
# Credentials, first one found wins (no code changes between laptop and VM):
#   1. $GOOGLE_APPLICATION_CREDENTIALS or /secrets/gcp-key.json   service-account key (laptop; ../secrets/gcp-key.json)
#   2. /gcloud/application_default_credentials.json               your own `gcloud auth application-default login`
#   3. nothing                                                    the GCP VM's own service account (production)

set -euo pipefail
REPO_DIR="${REPO_DIR:-/repo}"   # overridable for testing outside the container
cd "$REPO_DIR"

DATA_VERSION="${DATA_VERSION:-data-v1}"
REMOTE_NAME="gcs"
REMOTE_URL="${DVC_REMOTE_URL:-gs://${GCS_BUCKET:-polyhistor-215-project-data}/dvc_store}"

log() {  # one readable line, in the same columns as polyhistor_schema.logging.log: time, step, data version, event
  local event="DVC"; [ "${2:-info}" != info ] && event=$(printf '%s' "$2" | tr a-z A-Z)
  printf '%s  %-13s %-9s %-9s %s\n' "$(date -u +%H:%M:%S)" "dvc" "$DATA_VERSION" "$event" "$1"
}
die() { log "$1" error; exit 1; }

use_credentials() {
  local candidate
  for candidate in "${GOOGLE_APPLICATION_CREDENTIALS:-}" /secrets/gcp-key.json /gcloud/application_default_credentials.json; do
    if [ -n "$candidate" ] && [ -f "$candidate" ]; then
      export GOOGLE_APPLICATION_CREDENTIALS="$candidate"
      log "credentials: $candidate"
      return
    fi
  done
  unset GOOGLE_APPLICATION_CREDENTIALS
  log "credentials: none found in /secrets or /gcloud; using the machine's own service account (works on a GCP VM only)" warning
}

ensure_dvc() {
  # The repo belongs to the host user and the container runs as root: tell git that's fine.
  # (Safe here: this container only ever sees the one mounted repo.)
  git config --global --add safe.directory '*'
  local err
  if ! err=$(git rev-parse --git-dir 2>&1); then
    err=$(printf '%s' "$err" | tr '\n"' " '")
    die "git cannot read the repo at $REPO_DIR: $err"
  fi
  if [ ! -d .dvc ]; then
    dvc init
    log "initialized DVC (.dvc/ and .dvcignore): commit them"
  fi
  # macOS Finder drops .DS_Store files into folders; they are not data
  grep -qxF '.DS_Store' .dvcignore 2>/dev/null || echo '.DS_Store' >> .dvcignore
  if ! dvc remote list | grep -q "^${REMOTE_NAME}[[:space:]]"; then
    dvc remote add -d "$REMOTE_NAME" "$REMOTE_URL"
    log "DVC remote ${REMOTE_NAME} -> ${REMOTE_URL} (saved in .dvc/config: commit it)"
  fi
}

cmd_push() {
  local processed="data/processed/${DATA_VERSION}"
  [ -f "${processed}/manifest.json" ] || die "${processed}/manifest.json not found: build the data first (make pipeline)"
  local targets=() src
  for src in data/raw/*/; do [ -d "$src" ] && targets+=("${src%/}"); done   # every raw source: aic, wikiart, ...
  targets+=("$processed")
  [ -d data/tags ] && targets+=(data/tags)                        # LLM tags (make tag)
  [ -d data/descriptions ] && targets+=(data/descriptions)          # generated WikiArt descriptions (make describe)
  # Indexes are versioned only once their owner has built the real thing (not a placeholder)
  local kind meta
  for kind in images text; do
    meta="data/indexes/${DATA_VERSION}/${kind}/index_meta.json"
    if [ -f "$meta" ] && ! grep -q '"status": "placeholder"' "$meta"; then
      targets+=("data/indexes/${DATA_VERSION}/${kind}")
    fi
  done

  log "tracking: ${targets[*]}"
  dvc add "${targets[@]}"
  log "uploading to ${REMOTE_URL}"
  dvc push
  log "pushed ${DATA_VERSION}"

  # Print (never run) the git steps: commits and tags happen OUTSIDE the container, as in the tutorial
  cat <<EOF

Next, OUTSIDE the container (from the repo root), record this version in git:

  git add .dvc .dvcignore .gitignore data      # under data/, .gitignore lets only .dvc and .gitignore files through
  git status --short                          # expect: .dvc/config, .dvcignore, data/**/*.dvc, data/**/.gitignore
  git commit -m "Version ${DATA_VERSION} with DVC"
  git push

EOF
  if git rev-parse -q --verify "refs/tags/${DATA_VERSION}" >/dev/null; then
    echo "${DATA_VERSION} is already tagged: the catalog is unchanged; the new pointers (indexes, tags) travel with this commit."
  else
    cat <<EOF
Tag ${DATA_VERSION} on main once the pull request is merged:
  git checkout main && git pull && git tag -a ${DATA_VERSION} -m "${DATA_VERSION}" && git push origin ${DATA_VERSION}
EOF
  fi
  echo
}

cmd_pull() {
  ls data/raw/*.dvc data/processed/*.dvc >/dev/null 2>&1 || die "no .dvc files in data/: nothing has been versioned yet (or git pull first)"
  local f pointers=""
  for f in $(find data -name '*.dvc' | sort); do
    pointers="${pointers}${f} ($(sed -n 's/^ *nfiles: //p' "$f") files), "
  done
  log "pointer files in git: ${pointers%, }"
  log "downloading what they point to from ${REMOTE_URL}"
  # --force: files under data/ that were edited by hand are replaced with the versioned copy, without asking
  # (data/ is a working copy of what the pointers say; changes belong in a new version, not in place)
  dvc pull --force
  for f in $(find data -name '*.dvc' | sort); do
    local out="${f%.dvc}"
    log "on disk: ${out} ($(find "$out" -type f | wc -l | tr -d ' ') files, $(du -sh "$out" | cut -f1))"
  done
}

cmd_status() {
  dvc data status 2>/dev/null | head -n 40 || true
  dvc status --cloud
}

main() {
  local cmd="${1:-status}"
  use_credentials
  ensure_dvc
  case "$cmd" in
    push)   cmd_push ;;
    pull)   cmd_pull ;;
    status) cmd_status ;;
    *)      die "unknown command '$cmd' (use push, pull or status)" ;;
  esac
}

main "$@"
