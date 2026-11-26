"""Agent: the lens loop, the shared format, and the orchestrator, with a fake Claude and fake tools.
Run with `make test-agent` (inside the agent container). No API key, no MCP server, no cost."""

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from polyhistor_schema import ExhibitRequest
from src import lens as lens_module
from src.lens import available_lenses, run_lens, system_prompt
from src.orchestrator import build_exhibit

REQ = ExhibitRequest(brief="The modern city, 1860-1930", exhibit_size=2)


def tool_use(name, args, id="t1"):
    return SimpleNamespace(type="tool_use", name=name, input=args, id=id)


def said(text):
    return SimpleNamespace(type="text", text=text)


def reply(*blocks, stop="tool_use"):
    return SimpleNamespace(content=list(blocks), stop_reason=stop,
                           usage=SimpleNamespace(input_tokens=100, output_tokens=20))


def submission(links, themes=("Haussmann's boulevards",)):
    return {"reasoning": "Read the brief as Paris rebuilt.", "summary": "Paris rebuilt.",
            "themes": [{"name": t, "description": "The new streets.", "rationale": "The city's new form."} for t in themes],
            "links": [{"artwork_id": a, "theme": themes[0], "strength": s, "explanation": "A boulevard.",
                       "evidence": [{"kind": "image", "detail": "a wide wet street"}]} for a, s in links]}


class FakeClaude:
    """Replies with the scripted responses in order, and records every request."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []
        self.messages = SimpleNamespace(create=self.create)

    async def create(self, **request):
        self.requests.append({**request, "messages": list(request["messages"])})   # as it was when sent
        return self.replies.pop(0)


class FakeTools:
    def __init__(self, found=("aic:1", "aic:2")):
        self.found = found
        self.calls = []

    def definitions(self):
        return [{"name": "search_paintings", "description": "search", "input_schema": {"type": "object"}}]

    async def call(self, name, args):
        self.calls.append((name, args))
        return [{"type": "text", "text": json.dumps([{"artwork_id": a, "title": "x"} for a in self.found])}], False


def run(coro):
    return asyncio.run(coro)


def test_every_prompt_file_is_a_lens_and_placeholders_are_filled():
    assert available_lenses() == ["artist", "historical", "literary", "visual"]
    for lens in available_lenses():
        text = system_prompt(lens, REQ)
        assert "{{" not in text and f"**{lens}**" in text


def test_lens_searches_then_submits_and_invented_paintings_are_dropped():
    claude = FakeClaude(
        reply(said("Looking for the new boulevards."), tool_use("search_paintings", {"query": "wide boulevards"})),
        reply(tool_use("submit_result", submission([("aic:1", 0.9), ("aic:999", 0.8)]), id="t2")),
    )
    tools = FakeTools()
    lens_run = run(run_lens("historical", REQ, tools, client=claude, model="fake"))
    result = lens_run.result
    assert tools.calls == [("search_paintings", {"query": "wide boulevards"})]
    assert [t.theme_id for t in result.themes] == ["historical:haussmann-s-boulevards"]
    assert result.reasoning and result.themes[0].rationale == "The city's new form."
    assert [l.artwork_id for l in result.links] == ["aic:1"]          # aic:999 was never returned by a tool
    # the code records the real calls and the trace, whatever the model says about them
    assert [(c.name, c.arguments, c.artwork_ids) for c in result.tool_calls] == [
        ("search_paintings", {"query": "wide boulevards"}, ["aic:1", "aic:2"])]
    assert lens_run.trace[0].text == "Looking for the new boulevards."
    assert lens_run.trace[0].calls[0]["name"] == "search_paintings"
    assert list(lens_run.paintings) == ["aic:1"]                     # titles for the paintings it linked
    tool_names = [t["name"] for t in claude.requests[0]["tools"]]
    assert tool_names == ["search_paintings", "submit_result"]


def test_an_invalid_submission_goes_back_with_the_errors():
    bad = submission([("aic:1", 1.7)])                                    # strength must be 0 to 1
    claude = FakeClaude(
        reply(tool_use("search_paintings", {"query": "q"})),
        reply(tool_use("submit_result", bad, id="t2")),
        reply(tool_use("submit_result", submission([("aic:1", 0.7)]), id="t3")),
    )
    result = run(run_lens("visual", REQ, FakeTools(), client=claude, model="fake")).result
    feedback = claude.requests[2]["messages"][-1]["content"][0]
    assert feedback["is_error"] and "strength" in feedback["content"]
    assert result.links[0].strength == 0.7


def test_a_submission_cut_at_the_length_limit_is_sent_back():
    short = submission([("aic:1", 0.5)])                                  # valid JSON, but the reply was cut
    claude = FakeClaude(
        reply(tool_use("search_paintings", {"query": "q"})),
        reply(tool_use("submit_result", short, id="t2"), stop="max_tokens"),
        reply(tool_use("submit_result", submission([("aic:1", 0.5), ("aic:2", 0.9)]), id="t3")),
    )
    result = run(run_lens("visual", REQ, FakeTools(), client=claude, model="fake"))
    feedback = claude.requests[2]["messages"][-1]["content"][0]
    assert feedback["type"] == "tool_result" and feedback["tool_use_id"] == "t2" and feedback["is_error"]
    assert "cut off" in feedback["content"]
    assert len(result.result.links) == 2                                   # the second, complete submission
    assert result.trace[1].calls[0]["is_error"]


def test_tools_instructions_and_the_conversation_so_far_are_cached():
    claude = FakeClaude(reply(tool_use("search_paintings", {"query": "q"})),
                        reply(tool_use("submit_result", submission([("aic:1", 0.5)]), id="s")))
    run(run_lens("visual", REQ, FakeTools(), client=claude, model="fake"))
    first, second = claude.requests
    assert first["tools"][-1]["cache_control"] == second["system"][0]["cache_control"] == {"type": "ephemeral"}
    marked = lambda req: [b for m in req["messages"] if m["role"] == "user" for b in m["content"] if "cache_control" in b]
    assert len(marked(second)) == 1                                   # only the newest end of the conversation
    assert second["messages"][-1]["content"][-1]["cache_control"] == {"type": "ephemeral"}


def test_the_last_three_turns_force_a_submission():
    claude = FakeClaude(*[reply(tool_use("search_paintings", {"query": "q"}, id=f"t{i}")) for i in range(3)],
                        reply(tool_use("submit_result", submission([("aic:1", 0.5)]), id="s")))
    run(run_lens("visual", REQ, FakeTools(), client=claude, model="fake", max_turns=4))
    assert "tool_choice" not in claude.requests[0]
    forced = {"type": "tool", "name": "submit_result"}
    assert [r.get("tool_choice") for r in claude.requests[1:]] == [forced] * 3


def test_a_long_submission_keeps_its_strongest_links_and_two_pieces_of_evidence(monkeypatch):
    monkeypatch.setattr(lens_module, "MAX_LINKS", 2)
    sub = submission([("aic:1", 0.4), ("aic:2", 0.9), ("aic:3", 0.6)])
    sub["links"][0]["evidence"] *= 3                                    # three pieces of evidence
    claude = FakeClaude(reply(tool_use("search_paintings", {"query": "q"})), reply(tool_use("submit_result", sub, id="s")))
    found = run(run_lens("visual", REQ, FakeTools(found=("aic:1", "aic:2", "aic:3")), client=claude, model="fake"))
    assert [l.artwork_id for l in found.result.links] == ["aic:2", "aic:3"]   # the weakest dropped, order kept
    sub["links"] = sub["links"][:1]
    claude = FakeClaude(reply(tool_use("search_paintings", {"query": "q"})), reply(tool_use("submit_result", sub, id="s")))
    found = run(run_lens("visual", REQ, FakeTools(), client=claude, model="fake"))
    assert len(found.result.links[0].evidence) == 2
    assert len(claude.requests) == 2                                    # accepted at once: never sent back


def test_orchestrator_runs_lenses_reports_failures_and_prefers_agreement():
    scripts = {   # each lens's fake Claude: one search, then a submission
        "artist": [reply(tool_use("search_paintings", {"query": "a"})),
                   reply(tool_use("submit_result", submission([("aic:1", 0.6), ("aic:2", 0.9)], ("Caillebotte",)), id="s"))],
        "historical": [reply(tool_use("search_paintings", {"query": "h"})),
                       reply(tool_use("submit_result", submission([("aic:1", 0.6)]), id="s"))],
    }

    class PerLensClaude:   # routes each request to its lens's script by the lens name in the system prompt
        def __init__(self):
            self.messages = SimpleNamespace(create=self.create)

        async def create(self, **request):
            lens = next(l for l in scripts if f"**{l}**" in request["system"][0]["text"])
            return scripts[lens].pop(0)

    @asynccontextmanager
    async def connect():
        yield FakeTools()

    req = ExhibitRequest(brief="The modern city", lenses=["artist", "historical", "visual"], exhibit_size=1, debug=True)
    out = run(build_exhibit(req, connect=connect, client=PerLensClaude()))
    assert set(out.lenses) == {"artist", "historical"}
    assert set(out.traces) == {"artist", "historical"} and out.paintings["aic:1"].title == "x"
    assert "visual" in out.failed_lenses                       # its fake Claude had no script: the lens failed alone
    assert out.exhibit == ["aic:1"]                            # 0.6 + 0.6 + bonus for two lenses beats 0.9
    assert {t.lens for t in out.graph.themes} == {"artist", "historical"}


def test_unknown_lens_is_refused():
    with pytest.raises(ValueError, match="unknown lens"):
        run(build_exhibit(ExhibitRequest(brief="x", lenses=["astrology"]), connect=None, client=None))


def test_exhibits_endpoint_without_api_key_answers_503(monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(lens_module.llm, "_client", None)
    from src.main import app
    c = TestClient(app)
    assert c.get("/lenses").json() == available_lenses()
    response = c.post("/exhibits", json={"brief": "The modern city"})
    assert response.status_code == 503 and "ANTHROPIC_API_KEY" in response.json()["detail"]


def test_lens_pairs_must_join_its_own_links_and_use_its_own_types():
    sub = submission([("aic:1", 0.9), ("aic:2", 0.8)])
    pair = {"explanation": "x", "evidence": [{"kind": "knowledge", "detail": "d"}]}
    sub["pairs"] = [{**pair, "a": "aic:1", "b": "aic:2", "type": "historical:counterpoint"},   # kept
                    {**pair, "a": "aic:1", "b": "aic:2", "type": "artist:influence"},          # another lens's type
                    {**pair, "a": "aic:1", "b": "aic:9", "type": "historical:counterpoint"}]    # aic:9 not linked
    claude = FakeClaude(reply(tool_use("search_paintings", {"query": "q"})),
                        reply(tool_use("submit_result", sub, id="s")))
    result = run(run_lens("historical", REQ, FakeTools(), client=claude, model="fake")).result
    assert [(p.a, p.b, p.type, p.proposed_by) for p in result.pairs] == [
        ("aic:1", "aic:2", "historical:counterpoint", "historical")]
