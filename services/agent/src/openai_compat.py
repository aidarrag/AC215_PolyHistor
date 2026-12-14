"""An OpenAI-compatible stand-in for the Anthropic client (LLM_PROVIDER=openai). Owner: Sasha.

The lenses and the curator keep calling client.messages.create(...) with Anthropic's shapes (system blocks, tools with
input_schema, tool_use and tool_result blocks). This translates each call to POST {OPENAI_BASE_URL}/chat/completions
and the reply back into content blocks with the same attributes the loops read (.type, .text, .id, .name, .input,
response.stop_reason, response.usage). The server we use is Gemini on Vertex AI (pay per token, nothing hosted):

  OPENAI_BASE_URL=https://aiplatform.googleapis.com/v1/projects/<project>/locations/global/endpoints/openapi
  OPENAI_API_KEY=metadata      on GKE: a token from the pod's own identity (Workload Identity), no key anywhere
  OPENAI_API_KEY=$(gcloud auth print-access-token)      on a laptop, good for an hour
  AGENT_MODEL=google/gemini-3.5-flash-lite              (and AGENT_CURATOR_MODEL)

Any other OpenAI-compatible server (vLLM, Ollama) works the same way with its own URL and key. For testing without
Anthropic credits; the real deployment keeps LLM_PROVIDER=anthropic. What is lost here: images (the model only reads
the text a tool returned), prompt caching, strict tool schemas and the lenses' effort setting (AGENT_EFFORT). The
curator's call has its own two settings here (src/llm.py): a larger reply limit, OPENAI_CURATOR_MAX_TOKENS, and an
optional thinking level, OPENAI_CURATOR_EFFORT, sent as reasoning_effort.
"""

import json
import os
import re
import time
import uuid
from types import SimpleNamespace

import httpx

TIMEOUT = float(os.environ.get("OPENAI_TIMEOUT", "600"))
METADATA_TOKEN_URL = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"
THINK = re.compile(r"<think>.*?</think>\s*", re.S)  # a reasoning model's thoughts, when the server leaves them inline
IMAGE_NOTE = "[an image was here; this model only reads the text]"


def _get(block, key, default=None):
    """A field of a content block, whether it is a dict (what we build) or an object (what a reply holds)."""
    return block.get(key, default) if isinstance(block, dict) else getattr(block, key, default)


def _text(content) -> str:
    """The text of an Anthropic content value: a string, or a list of strings and blocks."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    parts = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
        elif _get(block, "type") == "text":
            parts.append(_get(block, "text", ""))
        elif _get(block, "type") == "image":
            parts.append(IMAGE_NOTE)
    return "\n".join(p for p in parts if p)


def tool_definition(tool: dict) -> dict | None:
    """An Anthropic tool as an OpenAI function; None for Anthropic's server-side tools (web search)."""
    if "input_schema" not in tool:
        return None
    return {
        "type": "function",
        "function": {
            "name": tool["name"],
            "description": tool.get("description", ""),
            "parameters": tool["input_schema"],
        },
    }


def choice_of(choice) -> str | dict:
    if not choice:
        return "auto"
    kind = _get(choice, "type")
    if kind == "tool":
        return {"type": "function", "function": {"name": _get(choice, "name")}}
    return "required" if kind == "any" else "auto"


# Gemini 3 and later refuse a function call sent back without the thought signature that came with it (a 400). The
# signature travels in each tool call's extra_content; a call the model never made (tests, a trace from elsewhere)
# passes validation with this value, which Google's thinking guide names for that purpose.
SKIP_SIGNATURE = {"google": {"thought_signature": "skip_thought_signature_validator"}}


# Added to the instructions when tools are offered: a small model leaves required fields out of a tool call (Gemini
# Flash-Lite dropped sections' titles and empty bench lists), and the API does not enforce the schema for it
REQUIRED_NOTE = (
    "\n\nWhen you call a tool, include every field its schema marks as required, in every object, even when a list "
    "is empty ([]). A call with a field missing is rejected."
)


def to_openai_messages(system, messages: list, google: bool = False, note: str = "") -> list[dict]:
    """Anthropic messages (and the system prompt) as OpenAI chat messages. A user message holding tool_result blocks
    becomes one 'tool' message per result, followed by a user message for any text beside them. A tool_use block
    carries back whatever extra fields the server sent with its call (Gemini's thought signature); with google=True
    a call that has none gets the skip value, so the request is not refused."""
    out = []
    if system or note:
        out.append({"role": "system", "content": _text(system) + note})
    for message in messages:
        role, content = message["role"], message["content"]
        if role == "assistant":
            calls, texts = [], []
            for block in [content] if isinstance(content, str) else content:
                if isinstance(block, str):
                    texts.append(block)
                elif _get(block, "type") == "text":
                    texts.append(_get(block, "text", ""))
                elif _get(block, "type") == "tool_use":
                    call = {
                        "id": _get(block, "id"),
                        "type": "function",
                        "function": {
                            "name": _get(block, "name"),
                            "arguments": json.dumps(_get(block, "input") or {}, ensure_ascii=False),
                        },
                        **(_get(block, "extra") or {}),
                    }
                    if google and not calls and "extra_content" not in call:
                        call["extra_content"] = SKIP_SIGNATURE
                    calls.append(call)
            entry = {"role": "assistant", "content": "\n".join(t for t in texts if t) or None}
            if calls:
                entry["tool_calls"] = calls
            out.append(entry)
            continue
        if isinstance(content, str):
            out.append({"role": "user", "content": content})
            continue
        rest = []
        for block in content:
            if _get(block, "type") == "tool_result":
                text = _text(_get(block, "content")) or "(no output)"
                if _get(block, "is_error"):
                    text = "Error: " + text
                out.append({"role": "tool", "tool_call_id": _get(block, "tool_use_id"), "content": text})
            else:
                rest.append(block)
        if rest:
            out.append({"role": "user", "content": _text(rest)})
    return out


def from_openai_reply(data: dict) -> SimpleNamespace:
    """The reply as the Anthropic-shaped response the loops read."""
    choice = (data.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    blocks = []
    text = THINK.sub("", message.get("content") or "").strip()
    if text:
        blocks.append(SimpleNamespace(type="text", text=text))
    for call in message.get("tool_calls") or []:
        function = call.get("function") or {}
        arguments = function.get("arguments")
        try:
            parsed = json.loads(arguments) if isinstance(arguments, str) else (arguments or {})
            if not isinstance(parsed, dict):
                raise ValueError("arguments are not an object")
        except (ValueError, TypeError) as err:
            blocks.append(SimpleNamespace(type="text", text=f"(the tool call's arguments were not valid JSON: {err})"))
            parsed = {}
        blocks.append(
            SimpleNamespace(
                type="tool_use",
                id=call.get("id") or f"call_{uuid.uuid4().hex[:12]}",
                name=function.get("name"),
                input=parsed,
                # what else the server attached to the call, sent back with it (Gemini: extra_content.thought_signature)
                extra={k: v for k, v in call.items() if k not in ("id", "type", "function", "index")},
            )
        )
    finish = choice.get("finish_reason")
    if any(b.type == "tool_use" for b in blocks):
        stop = "tool_use"
    elif finish == "length":
        stop = "max_tokens"
    else:
        stop = "end_turn"
    usage = data.get("usage") or {}
    return SimpleNamespace(
        content=blocks,
        stop_reason=stop,
        usage=SimpleNamespace(
            input_tokens=usage.get("prompt_tokens", 0) or 0,
            output_tokens=usage.get("completion_tokens", 0) or 0,
            cache_read_input_tokens=0,
            cache_creation_input_tokens=0,
        ),
        model=data.get("model"),
    )


class _Messages:
    def __init__(self, http: httpx.AsyncClient, base_url: str, api_key: str):
        self.http, self.base_url, self.api_key = http, base_url, api_key
        self._token: tuple[str, float] | None = None  # a metadata-server token and when it expires

    async def _bearer(self) -> str:
        """The Authorization value: the key as given, or a fresh token from the GCE metadata server (OPENAI_API_KEY=
        metadata: the pod's own identity on GKE, no key anywhere). Tokens last an hour; renewed five minutes early."""
        if self.api_key != "metadata":
            return self.api_key
        if self._token is None or self._token[1] < time.time():
            response = await self.http.get(METADATA_TOKEN_URL, headers={"Metadata-Flavor": "Google"}, timeout=10)
            response.raise_for_status()
            data = response.json()
            self._token = (data["access_token"], time.time() + int(data.get("expires_in", 3600)) - 300)
        return self._token[0]

    async def create(
        self,
        *,
        model: str,
        max_tokens: int,
        messages: list,
        system=None,
        tools=(),
        tool_choice=None,
        reasoning_effort: str | None = None,
        **kw,
    ):
        body: dict = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": to_openai_messages(
                system,
                messages,
                google=".googleapis.com" in self.base_url,
                note=REQUIRED_NOTE if any(tool_definition(t) for t in tools) else "",
            ),
        }
        if reasoning_effort:  # how much the model thinks before answering: the curator's call (llm.curator_options)
            body["reasoning_effort"] = reasoning_effort
        functions = [f for f in (tool_definition(t) for t in tools) if f]
        if functions:
            body["tools"] = functions
            body["tool_choice"] = choice_of(tool_choice)
        response = await self.http.post(
            f"{self.base_url}/chat/completions",
            json=body,
            headers={"Authorization": f"Bearer {await self._bearer()}"},
            timeout=TIMEOUT,
        )
        if response.status_code >= 400:
            raise RuntimeError(
                f"{self.base_url}/chat/completions answered {response.status_code}: {response.text[:400]}"
            )
        return from_openai_reply(response.json())


class AnthropicLike:
    """client.messages.create(...) as the Anthropic SDK offers it, over an OpenAI-compatible server. Where and how to
    sign in come from the environment (OPENAI_BASE_URL, OPENAI_API_KEY) unless given."""

    def __init__(self, base_url: str | None = None, api_key: str | None = None, http: httpx.AsyncClient | None = None):
        base_url = (os.environ.get("OPENAI_BASE_URL", "") if base_url is None else base_url).rstrip("/")
        api_key = os.environ.get("OPENAI_API_KEY", "none") if api_key is None else api_key
        if not base_url:
            raise RuntimeError("OPENAI_BASE_URL is not set: where the OpenAI-compatible server is (see .env.example)")
        self.messages = _Messages(http or httpx.AsyncClient(), base_url, api_key)
