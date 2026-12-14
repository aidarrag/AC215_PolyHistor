"""src/openai_compat.py: the Anthropic-shaped calls the lenses make, translated to an OpenAI-compatible server and
back, against a fake server (httpx.MockTransport). No network. Kind: unit."""

import asyncio
import importlib
import json
from types import SimpleNamespace

import httpx
import pytest
from src import openai_compat as oc


def serve(reply: dict, status: int = 200):
    """A fake OpenAI-compatible server that records the request and answers `reply`."""
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content) if request.content else None
        return httpx.Response(status, json=reply)

    client = oc.AnthropicLike(
        "http://fake/v1", "secret", http=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    return client, seen


REPLY = {
    "model": "google/gemini-3.5-flash-lite",
    "choices": [
        {
            "finish_reason": "tool_calls",
            "message": {
                "content": "<think>let me look</think>Searching for rain.",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "search_paintings", "arguments": '{"query": "rain"}'},
                        "extra_content": {"google": {"thought_signature": "sig-1"}},
                    },
                    {"id": "call_2", "type": "function", "function": {"name": "get_painting", "arguments": "not json"}},
                ],
            },
        }
    ],
    "usage": {"prompt_tokens": 120, "completion_tokens": 30},
}


def test_an_anthropic_conversation_becomes_openai_messages_tools_and_a_forced_choice():
    client, seen = serve(REPLY)
    tools = [
        {
            "name": "search_paintings",
            "description": "search",
            "input_schema": {"type": "object"},
            "cache_control": {"type": "ephemeral"},
        },
        {"type": "web_search_20250305", "name": "web_search", "max_uses": 3},  # Anthropic's server tool: dropped
    ]
    messages = [
        {"role": "user", "content": [{"type": "text", "text": "Brief: rain"}]},
        {
            "role": "assistant",
            "content": [
                SimpleNamespace(type="text", text="Looking."),
                SimpleNamespace(type="tool_use", id="call_0", name="search_paintings", input={"query": "x"}),
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "call_0",
                    "content": [
                        '{"artwork_id": "aic:1"}',
                        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "..."}},
                    ],
                    "is_error": False,
                },
                {"type": "text", "text": "Keep going.", "cache_control": {"type": "ephemeral"}},
            ],
        },
    ]
    response = asyncio.run(
        client.messages.create(
            model="google/gemini-3.5-flash-lite",
            max_tokens=100,
            system=[{"type": "text", "text": "You are a lens."}],
            tools=tools,
            messages=messages,
            tool_choice={"type": "tool", "name": "search_paintings"},
            output_config={"effort": "low"},  # Anthropic's effort setting: accepted, not sent
        )
    )
    body = seen["body"]
    assert seen["url"] == "http://fake/v1/chat/completions" and seen["auth"] == "Bearer secret"
    assert body["model"] == "google/gemini-3.5-flash-lite" and body["max_tokens"] == 100
    assert [m["role"] for m in body["messages"]] == ["system", "user", "assistant", "tool", "user"]
    assert body["messages"][0]["content"] == "You are a lens." + oc.REQUIRED_NOTE, (
        "tools offered: the required-fields note"
    )
    assistant = body["messages"][2]
    assert assistant["content"] == "Looking." and assistant["tool_calls"][0]["function"] == {
        "name": "search_paintings",
        "arguments": '{"query": "x"}',
    }
    tool = body["messages"][3]
    assert (
        tool["tool_call_id"] == "call_0"
        and tool["content"].startswith('{"artwork_id": "aic:1"}')
        and oc.IMAGE_NOTE in tool["content"]
    )
    assert body["messages"][4]["content"] == "Keep going."
    assert [t["function"]["name"] for t in body["tools"]] == ["search_paintings"], "the server tool is not sent"
    assert body["tool_choice"] == {"type": "function", "function": {"name": "search_paintings"}}
    assert "output_config" not in body and "chat_template_kwargs" not in body
    # and the reply, as the lens loop reads it
    assert response.stop_reason == "tool_use"
    assert [b.type for b in response.content] == ["text", "tool_use", "text", "tool_use"]
    assert response.content[0].text == "Searching for rain.", "the <think> block is stripped"
    use = response.content[1]
    assert (use.id, use.name, use.input) == ("call_1", "search_paintings", {"query": "rain"})
    assert use.extra == {"extra_content": {"google": {"thought_signature": "sig-1"}}}, (
        "kept, to send back with the call"
    )
    assert response.content[3].input == {} and "not valid JSON" in response.content[2].text
    assert (
        response.usage.input_tokens == 120
        and response.usage.output_tokens == 30
        and response.usage.cache_read_input_tokens == 0
    )


def test_plain_text_replies_and_the_stop_reasons():
    for finish, stop in (("stop", "end_turn"), ("length", "max_tokens")):
        client, seen = serve({"choices": [{"finish_reason": finish, "message": {"content": "Done."}}], "usage": {}})
        response = asyncio.run(
            client.messages.create(model="m", max_tokens=5, messages=[{"role": "user", "content": "hi"}], system="s")
        )
        assert response.stop_reason == stop and response.content[0].text == "Done."
        assert "tools" not in seen["body"] and "tool_choice" not in seen["body"]
        assert seen["body"]["messages"] == [{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}]


def test_reasoning_effort_is_sent_only_when_the_call_gives_one():
    for given, sent in (({"reasoning_effort": "low"}, "low"), ({}, None), ({"reasoning_effort": ""}, None)):
        client, seen = serve({"choices": [{"finish_reason": "stop", "message": {"content": "Done."}}], "usage": {}})
        asyncio.run(
            client.messages.create(model="m", max_tokens=5, messages=[{"role": "user", "content": "hi"}], **given)
        )
        assert seen["body"].get("reasoning_effort") == sent


def test_the_curators_reply_limit_and_thinking_level_by_provider(monkeypatch):
    from src import llm

    monkeypatch.delenv("OPENAI_CURATOR_EFFORT", raising=False)
    monkeypatch.delenv("OPENAI_CURATOR_MAX_TOKENS", raising=False)
    monkeypatch.setattr(llm, "PROVIDER", "anthropic")
    assert llm.curator_max_tokens() == 16000 and llm.curator_options() == {}, "Anthropic: as it was"
    monkeypatch.setenv("OPENAI_CURATOR_MAX_TOKENS", "48000")
    monkeypatch.setenv("OPENAI_CURATOR_EFFORT", "low")
    assert llm.curator_max_tokens() == 16000 and llm.curator_options() == {}, "the OPENAI_ settings are not Anthropic's"

    monkeypatch.setattr(llm, "PROVIDER", "openai")
    assert llm.curator_max_tokens() == 48000 and llm.curator_options() == {"reasoning_effort": "low"}
    monkeypatch.setenv("OPENAI_CURATOR_EFFORT", " High ")
    assert llm.curator_options() == {"reasoning_effort": "high"}
    monkeypatch.setenv("OPENAI_CURATOR_MAX_TOKENS", "")
    monkeypatch.setenv("OPENAI_CURATOR_EFFORT", "")
    assert llm.curator_max_tokens() == 32000, "the default: room for the thinking and the answer"
    assert llm.curator_options() == {}, "the default: no level is sent, the model decides"


def test_gemini_gets_its_thought_signatures_back_and_a_skip_value_where_there_is_none():
    signed = SimpleNamespace(
        type="tool_use", id="c1", name="f", input={}, extra={"extra_content": {"google": {"thought_signature": "sig"}}}
    )
    plain = SimpleNamespace(type="tool_use", id="c2", name="g", input={}, extra={})
    calls = oc.to_openai_messages(None, [{"role": "assistant", "content": [signed, plain]}], google=True)[0][
        "tool_calls"
    ]
    assert calls[0]["extra_content"] == {"google": {"thought_signature": "sig"}} and "extra_content" not in calls[1]
    # calls without one (a test's fake, a trace from another model): the skip value on the first call only
    bare = {"role": "assistant", "content": [SimpleNamespace(type="tool_use", id="c1", name="f", input={}), plain]}
    calls = oc.to_openai_messages(None, [bare], google=True)[0]["tool_calls"]
    assert calls[0]["extra_content"] == oc.SKIP_SIGNATURE and "extra_content" not in calls[1]
    assert "extra_content" not in oc.to_openai_messages(None, [bare])[0]["tool_calls"][0], (
        "other servers get nothing extra"
    )


def test_without_a_base_url_the_adapter_refuses_to_start():
    with pytest.raises(RuntimeError, match="OPENAI_BASE_URL"):
        oc.AnthropicLike("", "none")


def test_an_error_from_the_server_is_raised_with_its_status():
    client, _ = serve({"error": {"message": "model not found"}}, status=404)
    with pytest.raises(RuntimeError, match="404.*model not found"):
        asyncio.run(client.messages.create(model="m", max_tokens=5, messages=[{"role": "user", "content": "hi"}]))


def test_tool_choice_and_definitions():
    assert (
        oc.choice_of(None) == "auto"
        and oc.choice_of({"type": "auto"}) == "auto"
        and oc.choice_of({"type": "any"}) == "required"
    )
    assert oc.tool_definition(
        {"name": "f", "description": "d", "input_schema": {"type": "object"}, "strict": True}
    ) == {"type": "function", "function": {"name": "f", "description": "d", "parameters": {"type": "object"}}}
    assert oc.tool_definition({"type": "web_search_20250305", "name": "web_search"}) is None


def test_metadata_token_is_fetched_once_and_sent_as_the_bearer():
    calls = {"token": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "metadata.google.internal":
            calls["token"] += 1
            assert request.headers["metadata-flavor"] == "Google"
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        assert request.headers["authorization"] == "Bearer tok"
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": "ok"}}]})

    client = oc.AnthropicLike(
        "http://vertex/v1", "metadata", http=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    for _ in range(2):
        asyncio.run(
            client.messages.create(
                model="google/gemini-3.5-flash-lite", max_tokens=5, messages=[{"role": "user", "content": "hi"}]
            )
        )
    assert calls["token"] == 1, "the token is reused until it is about to expire"


def test_llm_client_switches_to_the_adapter_without_an_anthropic_key(monkeypatch):
    from src import llm

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://vertex/v1")
    monkeypatch.delenv("AGENT_MODEL", raising=False)
    importlib.reload(llm)
    try:
        assert llm.PROVIDER == "openai" and llm.MODEL == "google/gemini-3.5-flash-lite" and llm.server_tools() == []
        assert isinstance(llm.client(), oc.AnthropicLike)
    finally:
        monkeypatch.setenv("LLM_PROVIDER", "anthropic")
        importlib.reload(llm)
        assert llm.PROVIDER == "anthropic" and llm.MODEL == "claude-haiku-5-5"
