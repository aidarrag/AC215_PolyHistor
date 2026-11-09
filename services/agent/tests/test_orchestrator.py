"""Orchestrator: criteria and the rule, cross-linking, the curator's checks, and its fallback.
With a fake Claude: no cost. Run with `make test-agent`."""

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

from polyhistor_schema import (ConceptGraph, Evidence, ExhibitRequest, LensResult, Pair, PaintingLink,
                               PaintingSummary, Theme)
from src import curator, orchestrator, selection
from src.crosslink import crosslink
from src.lens import LensRun, pair_types


def theme(lens, name):
    return Theme(theme_id=f"{lens}:{name}", lens=lens, name=name, description=name)


def link(artwork_id, theme_id, strength=0.8, kind="catalog"):
    return PaintingLink(artwork_id=artwork_id, theme_id=theme_id, strength=strength, explanation="x",
                        evidence=[Evidence(kind=kind, detail="d")])


THEMES = [theme("historical", "boulevards"), theme("visual", "rain"), theme("artist", "caillebotte"),
          theme("literary", "flaneur")]
# p1 and p2 are strong on boulevards; p3 is the only painting for rain; p4 links two lenses; p5 rests on knowledge
LINKS = [link("p1", "historical:boulevards", 0.9), link("p2", "historical:boulevards", 0.9),
         link("p3", "visual:rain", 0.6), link("p4", "artist:caillebotte", 0.6), link("p4", "literary:flaneur", 0.6),
         link("p5", "historical:boulevards", 0.9, kind="knowledge"), link("p6", "visual:rain", 0.5, kind="generated")]
GRAPH = ConceptGraph(themes=THEMES, artwork_ids=["p1", "p2", "p3", "p4", "p5", "p6"], links=LINKS)
PAINTINGS = {f"p{i}": PaintingSummary(artwork_id=f"p{i}", title=f"P{i}", artist="Same" if i in (1, 2, 5) else f"A{i}")
             for i in range(1, 7)}


# ---------------------------------------------------------------------------- criteria and the rule
def test_criteria_are_checkable_facts():
    c = selection.criteria(GRAPH, {"p1": [["p2", 0.9]]})
    assert (c["p4"].agreement, c["p4"].fit) == (2, 0.6)
    assert c["p1"].evidence == "catalog" and c["p6"].evidence == "generated" and c["p5"].evidence == "knowledge"
    assert c["p1"].neighbours == ["p2"]


def test_rule_spreads_across_themes_caps_artists_and_prefers_grounded_evidence():
    picked = selection.choose(GRAPH, PAINTINGS, 4)
    assert picked[0] == "p4"                                    # two lenses: 0.6 + 0.6 + agreement bonus
    assert "p3" in picked                                       # the only painting for "rain"
    assert sum(a in picked for a in ("p1", "p2", "p5")) <= selection.MAX_PER_ARTIST
    g = selection.Graph(GRAPH)
    assert g.value("p1", []) > g.value("p5", [])                # same strength, p5 rests on knowledge alone


# ---------------------------------------------------------------------------- cross-linking
def test_crosslink_adds_new_links_and_drops_bad_ones():
    records = [{"artwork_id": a, "title": a} for a in GRAPH.artwork_ids]

    class Tools:
        async def call(self, name, args):
            return [{"type": "text", "text": json.dumps(records)}], False

    proposed = {"links": [
        {"artwork_id": "p1", "theme_id": "visual:rain", "strength": 0.7, "explanation": "wet street",
         "evidence": [{"kind": "catalog", "detail": "rain-soaked"}]},                       # new: kept
        {"artwork_id": "p1", "theme_id": "historical:boulevards", "strength": 0.9, "explanation": "again",
         "evidence": [{"kind": "tags", "detail": "haussmann"}]},                            # already linked: dropped
        {"artwork_id": "p9", "theme_id": "visual:rain", "strength": 0.5, "explanation": "?",
         "evidence": [{"kind": "knowledge", "detail": "?"}]},                               # unknown painting: dropped
        {"artwork_id": "p2", "theme_id": "visual:rain", "strength": 0.0, "explanation": "no link",
         "evidence": [{"kind": "knowledge", "detail": "-"}]},                               # out of format: only it goes
    ]}
    claude = SimpleNamespace(calls=0)

    async def create(**request):
        claude.calls += 1
        return SimpleNamespace(content=[SimpleNamespace(type="tool_use", input=proposed if claude.calls == 1 else {"links": []})])
    claude.messages = SimpleNamespace(create=create)
    new = asyncio.run(crosslink("The modern city", GRAPH, Tools(), client=claude, model="fake"))
    assert [(l.artwork_id, l.theme_id, l.added_by) for l in new] == [("p1", "visual:rain", "orchestrator")]


# ---------------------------------------------------------------------------- the curator
LENSES = {
    "historical": LensResult(lens="historical", summary="s", reasoning="r", themes=[THEMES[0]], links=LINKS[:2],
                             pairs=[Pair(a="p1", b="p2", type="historical:counterpoint", explanation="x",
                                         evidence=[Evidence(kind="knowledge", detail="d")], proposed_by="historical")]),
    "visual": LensResult(lens="visual", summary="s", reasoning="r", themes=[THEMES[1]], links=[LINKS[2]]),
}


def curation(**changes):
    base = {"argument": "The city rebuilt.", "weights": {"historical": 3, "visual": 1},
            "sections": [{"section_id": "s1", "title": "Boulevards", "idea": "i", "rating": "core",
                          "theme_ids": ["historical:boulevards"], "slots": 2, "why": "w"},
                         {"section_id": "s2", "title": "Rain", "idea": "i", "rating": "supporting",
                          "theme_ids": ["visual:rain"], "slots": 1, "why": "w"}],
            "picks": [{"artwork_id": "p1", "section_id": "s1", "role": "anchor", "reason": "r"},
                      {"artwork_id": "p4", "section_id": "s1", "role": "bridge", "reason": "r"},
                      {"artwork_id": "p3", "section_id": "s2", "role": "anchor", "reason": "r"}],
            "bench": [{"section_id": "s1", "artwork_ids": ["p2"]}],
            "pairs": [{"a": "p1", "b": "p3", "type": "visual:echo", "explanation": "x",
                       "evidence": [{"kind": "image", "detail": "d"}]}]}
    return {**base, **changes}


def dossier():
    criteria = selection.criteria(GRAPH, {"p1": [["p3", 0.9]], "p3": [["p1", 0.9]]})
    return curator.dossier("The modern city", 3, LENSES, GRAPH, PAINTINGS, criteria, selection.scores(GRAPH))


def test_pair_types_come_from_each_lens_prompt_file():
    assert "artist:influence" in pair_types("artist") and "visual:echo" in pair_types("visual")
    assert all(t.startswith("historical:") for t in pair_types("historical"))


def test_a_valid_curation_passes_the_checks():
    assert curator.check(curator.Curation(**curation()), dossier(), PAINTINGS) == []


def test_the_checks_catch_broken_rules():
    bad = curation(picks=[{"artwork_id": "p1", "section_id": "s1", "role": "support", "reason": "r"},
                          {"artwork_id": "p2", "section_id": "s1", "role": "support", "reason": "r"},
                          {"artwork_id": "p5", "section_id": "s2", "role": "anchor", "reason": "r"}],
                   pairs=[{"a": "p1", "b": "p4", "type": "visual:echo", "explanation": "x",
                           "evidence": [{"kind": "image", "detail": "d"}]}])
    errors = " | ".join(curator.check(curator.Curation(**bad), dossier(), PAINTINGS))
    assert "s1 needs exactly one anchor" in errors
    assert "3 works by Same" in errors
    assert "not image neighbours" in errors or "must be in the picks or the bench" in errors


class ScriptedClaude:
    def __init__(self, *inputs):
        self.inputs, self.requests = list(inputs), []
        self.messages = SimpleNamespace(create=self.create)

    async def create(self, **request):
        self.requests.append(request)
        given = self.inputs.pop(0)
        if given is None:   # an answer in prose, without the tool call
            return SimpleNamespace(content=[SimpleNamespace(type="text", text="Here is my plan...")])
        return SimpleNamespace(content=[SimpleNamespace(type="tool_use", id="c", input=given)])


def test_curator_fixes_its_answer_once_from_the_errors():
    broken = curation(picks=curation()["picks"][:2])          # 2 picks for 3 slots
    claude = ScriptedClaude(broken, curation())
    c = asyncio.run(curator.curate("The modern city", 3, LENSES, GRAPH, PAINTINGS,
                                   selection.criteria(GRAPH, {"p1": [["p3", 0.9]]}), selection.scores(GRAPH),
                                   client=claude, model="fake"))
    assert len(c.picks) == 3 and len(claude.requests) == 2
    assert "pick exactly 3" in claude.requests[1]["messages"][-1]["content"][0]["content"]


def test_curator_is_reminded_when_it_answers_without_the_tool():
    claude = ScriptedClaude(None, curation())
    c = asyncio.run(curator.curate("The modern city", 3, LENSES, GRAPH, PAINTINGS,
                                   selection.criteria(GRAPH, {"p1": [["p3", 0.9]]}), selection.scores(GRAPH),
                                   client=claude, model="fake"))
    assert len(c.picks) == 3 and "tool_choice" not in claude.requests[0]
    assert claude.requests[1]["messages"][-1]["content"] == "Call submit_exhibit with the exhibit now."


def test_build_exhibit_uses_the_curator_and_falls_back_to_the_rule(monkeypatch):
    monkeypatch.setattr("src.crosslink.ENABLED", False)
    runs = {k: LensRun(result=r, trace=[], paintings={a: PAINTINGS[a] for a in {l.artwork_id for l in r.links}})
            for k, r in LENSES.items()}

    async def fake_run_lenses(req, connect=None, client=None, progress=None):
        return runs, {}
    monkeypatch.setattr(orchestrator, "run_lenses", fake_run_lenses)

    @asynccontextmanager
    async def connect():
        class Tools:
            async def call(self, name, args):
                return [{"type": "text", "text": json.dumps({"p1": [["p3", 0.9]], "p3": [["p1", 0.9]]})}], False
        yield Tools()

    req = ExhibitRequest(brief="The modern city", exhibit_size=3)
    good = curation(picks=[{"artwork_id": "p1", "section_id": "s1", "role": "anchor", "reason": "r"},
                           {"artwork_id": "p2", "section_id": "s1", "role": "support", "reason": "r"},
                           {"artwork_id": "p3", "section_id": "s2", "role": "anchor", "reason": "r"}],
                    bench=[], pairs=[])
    out = asyncio.run(orchestrator.build_exhibit(req, connect=connect, client=ScriptedClaude(good)))
    assert out.curated_by == "curator" and out.exhibit == ["p1", "p2", "p3"]
    assert out.weights == {"historical": 0.75, "visual": 0.25}
    assert [p.type for p in out.pairs] == ["historical:counterpoint"]       # the lens's pair: both are shown

    out = asyncio.run(orchestrator.build_exhibit(req, connect=connect, client=ScriptedClaude({}, {})))   # broken twice
    assert out.curated_by == "rule" and len(out.exhibit) == 3 and out.sections == []


def test_a_curator_pair_needs_evidence():
    import pytest
    from pydantic import ValidationError
    with pytest.raises(ValidationError, match="evidence"):
        curator.Curation(**curation(pairs=[{"a": "p1", "b": "p3", "type": "visual:echo", "explanation": "both wet"}]))


def test_the_curator_gets_type_definitions_and_each_candidates_best_lens_finding():
    d = dossier()
    assert "historical:counterpoint" in d["pair_types"]["historical"] and d["pair_types"]["historical"]["historical:counterpoint"]
    best = {c["artwork_id"]: c["best"] for c in d["candidates"]}
    assert best["p1"]["explanation"] == "x" and best["p1"]["evidence"] == ["catalog"]


def test_a_pair_is_shown_once_whoever_proposed_it_and_in_whatever_order():
    ev = [{"kind": "knowledge", "detail": "d"}]
    repeat = curation(pairs=[{"a": "p2", "b": "p1", "type": "historical:counterpoint", "explanation": "again", "evidence": ev},   # the lens's, reversed
                             {"a": "p1", "b": "p2", "type": "artist:circle", "explanation": "another relation", "evidence": ev}])
    c = curator.Curation(**{**repeat, "bench": [{"section_id": "s1", "artwork_ids": ["p2"]}]})
    shown = [(p.type, p.proposed_by) for p in curator.pairs_shown(c, LENSES)]
    assert shown == [("historical:counterpoint", "historical"), ("artist:circle", "curator")]


def test_refine_reruns_only_the_curator_with_the_feedback_and_keeps_the_users_paintings():
    from polyhistor_schema import ExhibitResponse, RefineRequest
    prev = ExhibitResponse(brief="The modern city", exhibit=["p1", "p4", "p3"], graph=GRAPH, lenses=LENSES,
                           paintings=PAINTINGS, criteria=selection.criteria(GRAPH, {"p1": [["p3", 0.9]], "p3": [["p1", 0.9]]}))
    keeps_p2 = curation(picks=[{"artwork_id": "p2", "section_id": "s1", "role": "anchor", "reason": "r"},
                               {"artwork_id": "p4", "section_id": "s1", "role": "bridge", "reason": "r"},
                               {"artwork_id": "p3", "section_id": "s2", "role": "anchor", "reason": "r"}], bench=[], pairs=[])
    drops_p2 = curation(bench=[], pairs=[])                       # p1, p4, p3: leaves out the kept p2
    claude = ScriptedClaude(drops_p2, keeps_p2)
    out = asyncio.run(orchestrator.refine(RefineRequest(exhibit=prev, feedback="fewer boulevards", keep=["p2"]), client=claude))
    sent = json.loads(claude.requests[0]["messages"][0]["content"])
    assert sent["refine"] == {"feedback": "fewer boulevards", "keep": ["p2"], "current": ["p1", "p4", "p3"]}
    assert "p2 must stay in the exhibit" in claude.requests[1]["messages"][-1]["content"][0]["content"]
    assert out.curated_by == "curator" and "p2" in out.exhibit and out.lenses == prev.lenses
