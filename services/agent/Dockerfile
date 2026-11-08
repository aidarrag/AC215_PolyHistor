# Build from the repo root:  docker compose build agent   (context "." so the shared packages are visible)
# Same pattern as the other Python services; no models here (Claude runs at Anthropic, the tools in the mcp service).
FROM python:3.11-slim

RUN pip install --no-cache-dir uv==0.11.32
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1

WORKDIR /repo
# Shared packages first (path dependencies in pyproject.toml point here)
COPY packages/polyhistor_schema packages/polyhistor_schema

# Install exact locked dependencies before copying code, so code edits don't reinstall everything
COPY services/agent/pyproject.toml services/agent/uv.lock services/agent/
WORKDIR /repo/services/agent
RUN uv sync --frozen --no-dev

# The prompts are part of src/ (src/prompts/*.md): editing one rebuilds only this layer
COPY services/agent/src ./src
# The fake lenses' canned results (AGENT_FAKE, src/fake.py)
COPY services/agent/fixtures ./fixtures
# Uvicorn's own per-request lines are off: the agent logs one readable line per step instead
CMD ["uv", "run", "--frozen", "--no-sync", "uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000", \
     "--log-level", "warning", "--no-access-log"]
