# Build from the repo root:  docker compose build index-images   (context "." so the shared packages are visible)
FROM python:3.11-slim

RUN pip install --no-cache-dir uv==0.11.32
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1

WORKDIR /repo
# Shared packages first (path dependencies in pyproject.toml point here)
COPY packages/polyhistor_schema packages/polyhistor_schema
COPY packages/polyhistor_clip packages/polyhistor_clip

# Install exact locked dependencies before copying code, so code edits don't reinstall everything
COPY services/index_images/pyproject.toml services/index_images/uv.lock services/index_images/
WORKDIR /repo/services/index_images
RUN uv sync --frozen --no-dev

# CLIP weights are downloaded once, into the image, at build time (not at every container start); the container then
# runs offline. The model, weights file and pinned revision are set in packages/polyhistor_clip.
ENV HF_HOME=/opt/huggingface
RUN uv run --frozen --no-sync python -c "from polyhistor_clip import load_model; load_model()"
ENV HF_HUB_OFFLINE=1

COPY services/index_images/src ./src
CMD ["uv", "run", "--frozen", "--no-sync", "python", "-m", "src.main"]
