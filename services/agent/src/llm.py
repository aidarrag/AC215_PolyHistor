"""The one place the Claude client and its settings live. Owner: Moksha.

AGENT_MODEL       the model every lens runs on (default Sonnet: good tool use at a moderate price)
AGENT_EFFORT      how hard that model thinks: low, medium, high, xhigh or max. Empty (the default) leaves it to the
                  model's own default (Sonnet: high; Haiku: medium). A lens is a 12-turn search, and a small model
                  at low effort skips searches and stops early, so pair Haiku with high.
AGENT_WEB_SEARCH  1 gives every lens Anthropic's own web-search tool ($10 per 1,000 searches plus tokens; max 3 per
                  lens run). Off by default: search_wikipedia (src/tools.py) is the free one.
ANTHROPIC_API_KEY read from the environment (.env); without it the service starts but /exhibits answers 503.
"""

import os

MODEL = os.environ.get("AGENT_MODEL", "claude-sonnet-5-5")
EFFORT = os.environ.get("AGENT_EFFORT", "").strip()
MAX_TOKENS = 8000          # per reply: room for a full submit_result
WEB_SEARCH = os.environ.get("AGENT_WEB_SEARCH", "0") == "1"

_client = None


def client():
    """Created once, like the tag service's client. The SDK retries rate limits and server errors itself."""
    global _client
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
    return [{"type": "web_search_20250305", "name": "web_search", "max_uses": 3}] if WEB_SEARCH else []
