"""Fake lenses (src/fake.py): the fixture is in the shared format, AGENT_FAKE picks which lenses are fake, and the
orchestrator and the endpoint run on them with no API key. Hermetic: no model, no tools, no network."""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from polyhistor_schema import ExhibitRequest, ExhibitResponse, LensResult, PaintingSummary
from src import fake
from src.lens import available_lenses
from src.orchestrator import build_exhibit

REQ = ExhibitRequest(brief="The modern city, 1860-1930", exhibit_size=10)


def test_fixture_is_in_the_shared_format_and_covers_every_lens():
    data = json.loads(fake.FIXTURE.read_text())
    assert sorted(data["lenses"]) == available_lenses(), "a lens without a canned result would fail in fake mode"
    for name, raw in data["lenses"].items():
        result = LensResult(**raw)
        assert result.lens == name
        theme_ids = {t.theme_id for t in result.themes}
        for link in result.links:
            assert link.theme_id in theme_ids, f"{name}: link to unknown theme {link.theme_id}"
            assert link.artwork_id in data["paintings"], f"{name}: no PaintingSummary for {link.artwork_id}"
        assert all(t.theme_id.startswith(name + ":") for t in result.themes)
    for summary in data["paintings"].values():
        PaintingSummary(**summary)


@pytest.mark.parametrize("setting, expected", [
    ("0", set()), ("", set()), ("1", {"artist", "historical", "literary", "visual"}),
    ("visual,historical", {"visual", "historical"}), (" Visual , literary ", {"visual", "literary"}),
])
def test_agent_fake_setting_picks_the_fake_lenses(monkeypatch, setting, expected):
    monkeypatch.setenv("AGENT_FAKE", setting)
    assert fake.fake_lenses(available_lenses()) == expected


def test_an_unknown_lens_in_agent_fake_is_refused(monkeypatch):
    monkeypatch.setenv("AGENT_FAKE", "visual,sculpture")
    with pytest.raises(ValueError, match="sculpture"):
        fake.fake_lenses(available_lenses())


def test_fake_run_is_a_lens_run_with_only_the_paintings_it_links():
    run = fake.fake_run("visual", REQ)
    linked = {link.artwork_id for link in run.result.links}
    assert set(run.paintings) == linked
    assert run.trace and "no model was called" in run.trace[0].text
    assert not run.result.summary.startswith("(Fake lens")   # the brief the fixture was written for: no warning


def test_fake_run_warns_when_the_brief_is_not_the_fixtures():
    run = fake.fake_run("visual", ExhibitRequest(brief="Dutch still life"))
    assert run.result.summary.startswith("(Fake lens: canned result for")


def test_orchestrator_builds_an_exhibit_from_fake_lenses_without_tools_or_a_model(monkeypatch):
    monkeypatch.setenv("AGENT_FAKE", "1")

    def no_tools():
        raise AssertionError("a fake lens must not connect to the tools")

    response = asyncio.run(build_exhibit(REQ, connect=no_tools, client=object()))
    assert isinstance(response, ExhibitResponse)
    assert set(response.lenses) == set(available_lenses()) and not response.failed_lenses
    assert len(response.exhibit) == 10
    assert set(response.exhibit) <= set(response.graph.artwork_ids) <= set(response.paintings)
    assert set(response.scores) == set(response.graph.artwork_ids)
    # Without a model the exhibit is the rule's choice (src/selection.py): coverage of themes, not simply the top 10
    # scores, so it starts with the painting worth most on its own and then adds what the exhibit lacks
    assert response.curated_by == "rule" and response.exhibit[0] == list(response.scores)[0]
    top = response.exhibit[0]
    lens_of = {t.theme_id: t.lens for t in response.graph.themes}
    found_by = {lens_of[l.theme_id] for l in response.graph.links if l.artwork_id == top}
    assert found_by == set(available_lenses()), "the top painting is one every lens found (the agreement bonus)"


def test_mixed_fake_and_real_lenses(monkeypatch):
    """Fake lenses answer from the fixture; the real one goes through connect() and the client as usual."""
    monkeypatch.setenv("AGENT_FAKE", "visual,historical,literary")
    asked = []

    class Boom:
        async def __aenter__(self):
            asked.append("artist")
            raise RuntimeError("no MCP server in this test")

        async def __aexit__(self, *exc):
            return False

    response = asyncio.run(build_exhibit(REQ, connect=lambda: Boom(), client=object()))
    # The real lens connects; so do the orchestrator's own model steps (cross-linking, image neighbours), which run
    # because a real lens and a client are present. The fake lenses never connect.
    assert asked == ["artist"] * 3
    assert set(response.lenses) == {"visual", "historical", "literary"}
    assert "artist" in response.failed_lenses


def test_exhibits_endpoint_needs_no_api_key_when_every_requested_lens_is_fake(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("AGENT_FAKE", "1")
    import importlib
    from src import main as main_module
    importlib.reload(main_module)   # FAKE is read at import
    client = TestClient(main_module.app)
    assert client.get("/health").json()["fake_lenses"] == available_lenses()
    body = client.post("/exhibits", json={"brief": "The modern city, 1860-1930", "exhibit_size": 5}).json()
    assert len(body["exhibit"]) == 5 and body["scores"] and body["weights"] == {}
    # a real lens requested while the key is missing: still 503
    monkeypatch.setenv("AGENT_FAKE", "visual")
    importlib.reload(main_module)
    client = TestClient(main_module.app)
    assert client.post("/exhibits", json={"brief": "x", "lenses": ["artist"]}).status_code == 503
    assert client.post("/exhibits", json={"brief": "x", "lenses": ["visual"]}).status_code == 200
    monkeypatch.setenv("AGENT_FAKE", "0")
    importlib.reload(main_module)
