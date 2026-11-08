#!/usr/bin/env bash
# Publish one data version to the bucket as plain files, for the deployed API to mount.
#
#   make release-data        (or: deploy/release-data.sh)
#
# DVC keeps the bucket as a content-addressed cache (dvc_store/files/md5/...), which `make pull-data` turns back into
# data/. A Cloud Run instance can't run DVC at every cold start, so the API reads a *release*: a copy of data/ for one
# version, same layout, under gs://$GCS_BUCKET/releases/$DATA_VERSION/. Mounted at /bucket, DATA_DIR=/bucket/releases/
# $DATA_VERSION makes every path in polyhistor_schema.paths resolve unchanged.
#
# What goes in (what the API reads): processed/<v>/ (catalog, images, manifest), indexes/<v>/ (FAISS, saved text
# vectors, meta), tags/<TAGS_VERSION>/. What stays out: raw/ (the 2.5 GB WikiArt pull; the API never reads raw/),
# chroma/ (the server's own storage; the embedded mode restores from the saved vectors instead).
# Needs the version on disk (make pull-data) and a gcloud login that can write the bucket.

source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
cd "$REPO_ROOT"
DEST="gs://$GCS_BUCKET/releases/$DATA_VERSION"

for d in "data/processed/$DATA_VERSION" "data/indexes/$DATA_VERSION" "data/tags/$TAGS_VERSION"; do
  [ -d "$d" ] || { echo "Missing $d: run make pull-data first"; exit 1; }
done
[ -f "data/indexes/$DATA_VERSION/text/chunks.parquet" ] || echo "Note: no saved text vectors in data/indexes/$DATA_VERSION/text; the embedded text index can't restore (run index-text once)"

say "Release $DATA_VERSION -> $DEST"
gcloud storage rsync --recursive --exclude='\.DS_Store$' "data/processed/$DATA_VERSION" "$DEST/processed/$DATA_VERSION"
gcloud storage rsync --recursive "data/indexes/$DATA_VERSION" "$DEST/indexes/$DATA_VERSION"
gcloud storage rsync --recursive "data/tags/$TAGS_VERSION" "$DEST/tags/$TAGS_VERSION"
say "Published. Contents:"
gcloud storage ls "$DEST/" "$DEST/processed/$DATA_VERSION/" "$DEST/indexes/$DATA_VERSION/" | sed 's/^/  /'
