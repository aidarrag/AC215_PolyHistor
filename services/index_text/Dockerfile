# Build from the repo root:  docker compose build index_text   (context "." so the shared packages are visible)
FROM python:3.11-slim

RUN pip install --no-cache-dir uv==0.11.32
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1

WORKDIR /repo
# Shared packages first (path dependencies in pyproject.toml point here)
COPY packages/polyhistor_schema packages/polyhistor_schema

# Install exact locked dependencies before copying code, so code edits don't reinstall everything
COPY services/index_text/pyproject.toml services/index_text/uv.lock services/index_text/
WORKDIR /repo/services/index_text
RUN uv sync --frozen --no-dev

# Model weights are downloaded once, into the image, at build time (not at every container start); the container
# then runs offline. Keep in step with DEFAULT_MODEL / DEFAULT_REVISION in src/main.py.
ARG TEXT_EMBEDDING_MODEL=BAAI/bge-base-en-v1.5
ARG TEXT_EMBEDDING_REVISION=a5beb1e3e68b9ab74eb54cfd186867f64f240e1a
ENV HF_HOME=/opt/huggingface
RUN uv run --frozen --no-sync python -c "from sentence_transformers import SentenceTransformer; \
SentenceTransformer('${TEXT_EMBEDDING_MODEL}', revision='${TEXT_EMBEDDING_REVISION}')"
ENV HF_HUB_OFFLINE=1

COPY services/index_text/src ./src
CMD ["uv", "run", "--frozen", "--no-sync", "python", "-m", "src.main"]
