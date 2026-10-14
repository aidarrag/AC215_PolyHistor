# Build from the repo root:  docker compose build preprocess   (context "." so the shared packages are visible)
FROM python:3.11-slim

RUN pip install --no-cache-dir uv==0.11.32
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1

WORKDIR /repo
# Shared packages first (path dependencies in pyproject.toml point here)
COPY packages/polyhistor_schema packages/polyhistor_schema

# Install exact locked dependencies before copying code, so code edits don't reinstall everything
COPY services/preprocess/pyproject.toml services/preprocess/uv.lock services/preprocess/
WORKDIR /repo/services/preprocess
RUN uv sync --frozen --no-dev

COPY services/preprocess/src ./src
CMD ["uv", "run", "--frozen", "--no-sync", "python", "-m", "src.main"]
