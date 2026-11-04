# Build from the repo root:  docker compose build tag   (context "." so the shared packages are visible)
# Same pattern as the pipeline services (services/ingest/Dockerfile).
FROM python:3.11-slim

RUN pip install --no-cache-dir uv==0.11.32
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1

WORKDIR /repo
# Shared packages first (path dependencies in pyproject.toml point here)
COPY packages/polyhistor_schema packages/polyhistor_schema

# Install exact locked dependencies before copying code, so code edits don't reinstall everything
COPY services/tag/pyproject.toml services/tag/uv.lock services/tag/
WORKDIR /repo/services/tag
RUN uv sync --frozen --no-dev

# Prompt versions and the eval set are data the code reads; edits rebuild only these layers
COPY services/tag/prompts ./prompts
COPY services/tag/eval ./eval
COPY services/tag/src ./src
ENTRYPOINT ["uv", "run", "--frozen", "--no-sync", "python", "-m", "src.main"]
