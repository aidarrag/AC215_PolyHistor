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

COPY services/api/src ./src
CMD ["uv", "run", "--frozen", "--no-sync", "uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000"]
