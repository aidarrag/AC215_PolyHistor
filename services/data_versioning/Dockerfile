# Build from the repo root:  docker compose build data-versioning
# Run through make:           make push-data | make pull-data | make data-status
#
# Based on the AC215 data-versioning tutorial (Lecture 11): DVC + dvc-gs in a uv environment.
# Unlike the tutorial there is no gcsfuse mount: after `make pipeline` the data is already on disk,
# and DVC reads and writes the bucket's dvc_store/ folder directly through dvc-gs.
FROM python:3.11-slim

# DVC needs git: it records versions as small .dvc files that git tracks
RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv==0.11.32
# The environment lives outside /repo, because the repo is mounted over /repo at run time
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv PATH=/opt/venv/bin:$PATH \
    DVC_NO_ANALYTICS=1

WORKDIR /opt/data_versioning
COPY services/data_versioning/pyproject.toml services/data_versioning/uv.lock ./
RUN uv sync --frozen --no-dev

COPY services/data_versioning/dvc_tool.sh /usr/local/bin/dvc_tool
RUN chmod +x /usr/local/bin/dvc_tool

WORKDIR /repo
ENTRYPOINT ["dvc_tool"]
CMD ["status"]
