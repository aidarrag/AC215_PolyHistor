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
OPENAI_CURATOR_MAX_TOKENS  with LLM_PROVIDER=openai only: the limit of the curator's reply, which its thinking and
                  its answer share. Default 32000: see curator_max_tokens below.
OPENAI_CURATOR_EFFORT  with LLM_PROVIDER=openai only: how much the curator's model thinks before it answers (low,
                  medium or high). Empty by default: nothing is sent and the model decides.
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


def curator_max_tokens() -> int:
    """The limit of the curator's reply: its thinking and its answer share it. 16,000 with Anthropic. With
    LLM_PROVIDER=openai, OPENAI_CURATOR_MAX_TOKENS, 32,000 unless set: Gemini 3.8 Flash thinks for 7,000 to 27,000
    tokens before an answer of about 3,000. At 16,000 about half its replies were cut while still thinking
    (finish_reason length, no submit_exhibit) and the exhibit fell back to the rule; at 32,000, 5 of 5 were complete,
    in 58 to 146 s (one brief's request, 13 December 2026). The largest used 29,200: raise it if replies are cut."""
    if PROVIDER == "anthropic":
        return 16000
    return int(os.environ.get("OPENAI_CURATOR_MAX_TOKENS") or 32000)


def curator_options() -> dict:
    """What else the curator's call adds to messages.create. Nothing with Anthropic. With LLM_PROVIDER=openai, a
    thinking level when OPENAI_CURATOR_EFFORT names one (low, medium, high); by default nothing, and the model
    decides. Low is not the default: in real briefs its calls took 2.5 to 4 minutes, and two of four replies picked
    11 and 8 paintings for an exhibit of 10. A thinking budget in tokens is not an option: this model ignores it."""
    if PROVIDER == "anthropic":
        return {}
    level = os.environ.get("OPENAI_CURATOR_EFFORT", "").strip().lower()
    return {"reasoning_effort": level} if level else {}


def server_tools() -> list[dict]:
    """Tools Anthropic runs itself (added to every lens's tool list)."""
    if PROVIDER != "anthropic":
        return []  # only Anthropic runs tools server-side; search_wikipedia stays
    return [{"type": "web_search_20250305", "name": "web_search", "max_uses": 3}] if WEB_SEARCH else []
