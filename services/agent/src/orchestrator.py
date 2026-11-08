"""The orchestrator: runs the lenses, merges what they found, and picks the exhibit.

OPEN DECISION (docs/decisions.md): how the orchestrator should work. Owner: TBD.
Everything below `merge` is a PLACEHOLDER so the skeleton runs end to end; replace it once the team decides:
  - which links to add between paintings and other lenses' themes (today: only the links each lens made)
  - how to pick the final paintings (today: a simple score; an LLM, a coverage/diversity rule, or both?)
  - whether to send a lens back for a second round when a theme comes back thin

What stays: run_lenses (every lens in parallel, a failed lens reported, not fatal) and the ExhibitResponse format.
Each lens's reasoning, theme rationales and recorded tool calls arrive in its LensResult, for whatever the
orchestrator decides to do with them (and for explaining the exhibit).
"""

import asyncio
import time

from polyhistor_schema import ConceptGraph, ExhibitRequest, ExhibitResponse, LensResult, PaintingLink
from polyhistor_schema.logging import duration, log
from src.fake import fake_lenses, fake_run
from src.lens import LensRun, available_lenses, run_lens
from src.tools import McpTools


async def run_lenses(req: ExhibitRequest, connect=McpTools.connect, client=None) -> tuple[dict, dict]:
    """Every requested lens at once, each with its own tool connection. Returns ({lens: LensRun}, {lens: error})."""
    lenses = req.lenses or available_lenses()
    unknown = sorted(set(lenses) - set(available_lenses()))
    if unknown:
        raise ValueError(f"unknown lens {', '.join(unknown)}; available: {', '.join(available_lenses())}")

    fake = fake_lenses(available_lenses())   # AGENT_FAKE (src/fake.py): these lenses answer from the fixture

    async def one(lens: str) -> LensRun:
        if lens in fake:
            return fake_run(lens, req)
        async with connect() as tools:
            return await run_lens(lens, req, tools, client=client)

    outcomes = await asyncio.gather(*(one(lens) for lens in lenses), return_exceptions=True)
    results = {lens: r for lens, r in zip(lenses, outcomes) if isinstance(r, LensRun)}
    failed = {lens: f"{type(r).__name__}: {r}" for lens, r in zip(lenses, outcomes) if not isinstance(r, LensRun)}
    for lens, error in failed.items():
        log("agent", "FAILED", f"{lens}: {error}", level="warning")
    return results, failed


def merge(results: list[LensResult]) -> ConceptGraph:
    """All themes; one link per (painting, theme), the strongest if a lens linked the same pair twice."""
    themes = [t for r in results for t in r.themes]
    links: dict[tuple[str, str], PaintingLink] = {}
    for link in (l for r in results for l in r.links):
        key = (link.artwork_id, link.theme_id)
        if key not in links or link.strength > links[key].strength:
            links[key] = link
    pool = list(dict.fromkeys(l.artwork_id for l in links.values()))
    return ConceptGraph(themes=themes, artwork_ids=pool, links=list(links.values()))


def score_candidates(graph: ConceptGraph) -> dict[str, float]:
    """PLACEHOLDER: each painting scores the sum of its link strengths, plus a bonus for every extra lens that found
    it (paintings several lenses agree on are what the wireframe's graph makes visible). Returned for every painting
    in the pool, best first, and sent to the page as ExhibitResponse.scores."""
    lens_of = {t.theme_id: t.lens for t in graph.themes}
    score: dict[str, float] = {}
    lenses: dict[str, set[str]] = {}
    for link in graph.links:
        score[link.artwork_id] = score.get(link.artwork_id, 0) + link.strength
        lenses.setdefault(link.artwork_id, set()).add(lens_of[link.theme_id])
    fused = {a: round(score[a] + 0.5 * (len(lenses[a]) - 1), 4) for a in score}
    return dict(sorted(fused.items(), key=lambda kv: kv[1], reverse=True))


def choose_exhibit(graph: ConceptGraph, size: int) -> list[str]:
    """The top `size` paintings by score_candidates."""
    return list(score_candidates(graph))[:size]


async def build_exhibit(req: ExhibitRequest, connect=McpTools.connect, client=None) -> ExhibitResponse:
    started = time.time()
    runs, failed = await run_lenses(req, connect=connect, client=client)
    if not runs:
        raise RuntimeError("every lens failed: " + "; ".join(f"{k}: {v}" for k, v in failed.items()))
    graph = merge([r.result for r in runs.values()])
    scores = score_candidates(graph)
    exhibit = list(scores)[:req.exhibit_size]
    log("agent", "EXHIBIT", f"\"{req.brief}\" -> {len(graph.themes)} themes · {len(graph.artwork_ids)} candidates · "
        f"{len(graph.links)} links · exhibit of {len(exhibit)} in {duration(time.time() - started)}"
        + (f" ({len(failed)} lens{'es' if len(failed) > 1 else ''} failed)" if failed else ""))
    paintings = {a: p for r in runs.values() for a, p in r.paintings.items()}
    return ExhibitResponse(brief=req.brief, exhibit=exhibit, graph=graph,
                           lenses={lens: r.result for lens, r in runs.items()}, paintings=paintings,
                           failed_lenses=failed, scores=scores,
                           traces={lens: r.trace for lens, r in runs.items()} if req.debug else None)
