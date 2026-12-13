"""The one place the Claude client and its settings live. Owner: Moksha.

AGENT_MODEL       the model every lens runs on. Default Haiku 5.5: a twentieth of Sonnet's price, faster, and built
                  for sub-agent work; the curator (Opus, AGENT_CURATOR_MODEL) is where the judgement is.
AGENT_EFFORT      how hard that model thinks: low, medium, high, xhigh or max; empty leaves it to the model's own
                  default (Haiku: medium). Default high: a lens is a 12-turn search, and a small model at low
                  effort skips searches and stops early.
AGENT_WEB_SEARCH  1 gives every lens Anthropic's own web-search tool ($10 per 1,000 searches plus tokens; max 3 per
                  lens run). Off by default: search_wikipedia (src/tools.py) is the free one.
ANTHROPIC_API_KEY read from the environment (.env); without it the service starts but /exhibits answers 503.
LLM_PROVIDER      anthropic (default) or openai: the same calls go to an OpenAI-compatible server instead
                  (src/openai_compat.py: Gemini on Vertex AI), for testing without credits. Then OPENAI_BASE_URL and
                  OPENAI_API_KEY say where, AGENT_MODEL names the model there (default google/gemini-3.5-flash-lite),
                  and the key above is not needed.
"""

import os

PROVIDER = os.environ.get("LLM_PROVIDER", "anthropic").strip().lower() or "anthropic"
MODEL = os.environ.get("AGENT_MODEL") or (
    "claude-haiku-5-5" if PROVIDER == "anthropic" else "google/gemini-3.5-flash-lite"
)
EFFORT = os.environ.get("AGENT_EFFORT", "high").strip()
MAX_TOKENS = 16000  # per reply: the model's thinking and a full submit_result (5 themes, 15 links with
# evidence: ~6k tokens) share it. At 8000 Haiku's submissions were cut short (measured:
# 6-13k per submitting reply). Don't raise it to fix cuts: keep submissions small instead
# (lens.py MAX_LINKS, MAX_EVIDENCE); much above ~21k the SDK also wants streaming
WEB_SEARCH = os.environ.get("AGENT_WEB_SEARCH", "0") == "1"

_client = None


def client():
    """Created once, like the tag service's client. The SDK retries rate limits and server errors itself."""
    global _client
    if _client is None and PROVIDER == "openai":
        from src.openai_compat import AnthropicLike

        _client = AnthropicLike()
    if _client is None:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise RuntimeError("ANTHROPIC_API_KEY is not set: add it to .env (see .env.example)")
        from anthropic import AsyncAnthropic

        _client = AsyncAnthropic(max_retries=5)
    return _client


def effort() -> dict:
    """The request fields that set the effort (none when AGENT_EFFORT is empty: the model's default)."""
    return {"output_config": {"effort": EFFORT}} if EFFORT else {}


def server_tools() -> list[dict]:
    """Tools Anthropic runs itself (added to every lens's tool list)."""
    if PROVIDER != "anthropic":
        return []  # only Anthropic runs tools server-side; search_wikipedia stays
    return [{"type": "web_search_20250305", "name": "web_search", "max_uses": 3}] if WEB_SEARCH else []
