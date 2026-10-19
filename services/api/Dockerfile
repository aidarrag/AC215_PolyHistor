# Build from the repo root:  docker compose build api   (context "." so the shared packages are visible)
FROM python:3.11-slim

RUN pip install --no-cache-dir uv==0.11.32
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1

WORKDIR /repo
# Shared packages first (path dependencies in pyproject.toml point here)
COPY packages/polyhistor_schema packages/polyhistor_schema
COPY packages/polyhistor_search packages/polyhistor_search
COPY packages/polyhistor_clip packages/polyhistor_clip
# Install exact locked dependencies before copying code, so code edits don't reinstall everything
COPY services/api/pyproject.toml services/api/uv.lock services/api/
WORKDIR /repo/services/api
RUN uv sync --frozen --no-dev

# Model weights are downloaded once, into the image, at build time, as in index-text and index-images: the API then
# runs offline, and its first search doesn't wait for a download. The same pinned models the indexes were built with
# (text: services/index_text DEFAULT_MODEL / DEFAULT_REVISION; CLIP: packages/polyhistor_clip).
ARG TEXT_EMBEDDING_MODEL=BAAI/bge-base-en-v1.5
ARG TEXT_EMBEDDING_REVISION=a5beb1e3e68b9ab74eb54cfd186867f64f240e1a
ENV HF_HOME=/opt/huggingface
RUN uv run --frozen --no-sync python -c "from sentence_transformers import SentenceTransformer; \
SentenceTransformer('${TEXT_EMBEDDING_MODEL}', revision='${TEXT_EMBEDDING_REVISION}'); \
from polyhistor_clip import load_model; load_model()"
ENV HF_HUB_OFFLINE=1

COPY services/api/src ./src
# Uvicorn's own per-request lines are off: the API logs one readable SEARCH line per search instead
CMD ["uv", "run", "--frozen", "--no-sync", "uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000", \
     "--log-level", "warning", "--no-access-log"]
