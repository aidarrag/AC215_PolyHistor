"""The orchestrator: from the lenses' work to a sectioned exhibit. Owner: Moksha. Design: docs/decisions.md.

  1. Research   run_lenses: every lens at once (a failed lens is reported, not fatal). Each returns themes, links
                with evidence, its reasoning, and up to 5 typed painting pairs.
  2. Connect    merge everything into one graph (code), and fetch what the curator needs besides it (prepare()): each
                painting's card (record and a small image) and its image neighbours (CLIP).
  3. Curate     one strong-model call (src/curator.py) that reads all of it and finds the connections across lenses:
                3-5 sections rated core or supporting, the exhibit by section with roles, pairs across lenses and
                sections, a bench, the argument. Checked by code.
  4. Interact   on the page (services/frontend): select, swap, add, remove, keep, refine.

The curator runs only when there is an API key and at least one real lens (AGENT_FAKE runs stay free); without them,
or if it fails its checks twice, the exhibit is the rule's choice (src/selection.py, curated_by "rule").
"""

import asyncio
import json
import time

from polyhistor_schema import ConceptGraph, ExhibitRequest, ExhibitResponse, LensResult, PaintingLink, RefineRequest
from polyhistor_schema.logging import duration, log

from src import curator, llm, selection
from src.fake import fake_lenses, fake_run
from src.lens import LensFailed, LensRun, available_lenses, run_lens
from src.tools import Tools


def _quiet(message: str) -> None:
    """The default progress reporter: nothing (POST /exhibits and the CLI don't stream progress)."""


async def run_lenses(
    req: ExhibitRequest, connect=Tools.connect, client=None, progress=_quiet, failed_traces: dict | None = None
) -> tuple[dict, dict]:
    """Every requested lens at once, each with its own tool connection. Returns ({lens: LensRun}, {lens: error}).
    failed_traces, if given, is filled with the trace of each lens that ran out of turns (LensFailed)."""
    lenses = req.lenses or available_lenses()
    unknown = sorted(set(lenses) - set(available_lenses()))
    if unknown:
        raise ValueError(f"unknown lens {', '.join(unknown)}; available: {', '.join(available_lenses())}")

    fake = fake_lenses(available_lenses())  # AGENT_FAKE (src/fake.py): these lenses answer from the fixture

    async def one(lens: str) -> LensRun:
        try:
            if lens in fake:
                run = fake_run(lens, req)
            else:
                async with connect() as tools:
                    run = await run_lens(lens, req, tools, client=client)
        except Exception:
            progress(f"The {lens} lens failed; the others carry on")
            raise
        found = len({l.artwork_id for l in run.result.links})
        progress(f"The {lens} lens is done: {len(run.result.themes)} angles, {found} paintings")
        return run

    outcomes = await asyncio.gather(*(one(lens) for lens in lenses), return_exceptions=True)
    results = {lens: r for lens, r in zip(lenses, outcomes, strict=False) if isinstance(r, LensRun)}
    failed = {
        lens: f"{type(r).__name__}: {r}"
        for lens, r in zip(lenses, outcomes, strict=False)
        if not isinstance(r, LensRun)
    }
    for lens, error in failed.items():
        log("agent", "FAILED", f"{lens}: {error}", level="warning")
    if failed_traces is not None:
        failed_traces.update(
            {lens: r.trace for lens, r in zip(lenses, outcomes, strict=False) if isinstance(r, LensFailed)}
        )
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


def models_available(req: ExhibitRequest, client) -> bool:
    """The curator calls a model: only with a key, and not when every lens is fake (free runs)."""
    if set(req.lenses or available_lenses()) <= fake_lenses(available_lenses()):
        return False
    try:
        client or llm.client()
        return True
    except RuntimeError:
        return False


async def _call(connect, name: str, args: dict) -> list | None:
    """One tool call for the orchestrator; a failure is logged and returns None (the curator can do without)."""
    try:
        async with connect() as tools:
            content, failed = await tools.call(name, args)
        if failed:
            raise RuntimeError(content[0].get("text", "")[:200])
        return content
    except Exception as err:
        log("agent", "FACTS", f"{name} skipped: {type(err).__name__}: {err}", level="warning")
        return None


def _json(content: list | None) -> dict:
    found = json.loads(content[0]["text"]) if content else {}
    return found if isinstance(found, dict) else {}


async def prepare(artwork_ids: list[str], connect) -> tuple[dict, dict]:
    """What the curator reads besides the research: (image neighbours, cards), fetched at the same time."""
    near, content = await asyncio.gather(
        _call(connect, "image_neighbours", {"artwork_ids": artwork_ids, "k": 3}),
        _call(connect, "get_cards", {"artwork_ids": artwork_ids}),
    )
    return _json(near), curator.cards_by_id(content) if content else {}


def curated(response: dict, curation, lenses: dict[str, LensResult]) -> ExhibitResponse:
    """The response with the curator's structure: picks in section order (anchor first), bench, pairs, argument."""
    order = {s.section_id: i for i, s in enumerate(curation.sections)}
    picks = sorted(curation.picks, key=lambda p: (order[p.section_id], p.role != "anchor"))
    return ExhibitResponse(
        **response,
        curated_by="curator",
        exhibit=[p.artwork_id for p in picks],
        argument=curation.argument,
        sections=curation.sections,
        picks=picks,
        bench={b.section_id: b.artwork_ids for b in curation.bench},
        pairs=curator.pairs_shown(curation, lenses),
    )


async def refine(req: RefineRequest, connect=Tools.connect, client=None, progress=_quiet) -> ExhibitResponse:
    """Re-run only the curator on an exhibit's existing research (no lenses: about a minute), following
    the user's feedback and keeping the paintings they chose. Fails rather than falling back: the user asked for this."""
    prev = req.exhibit
    size = req.exhibit_size or len(prev.exhibit)
    keep = [a for a in dict.fromkeys(req.keep) if a in prev.graph.artwork_ids]
    if len(keep) > size:
        raise ValueError(f"{len(keep)} paintings kept but the exhibit holds {size}")
    progress(f'The curator is reworking the exhibit: "{req.feedback}"')
    near, cards = await prepare(prev.graph.artwork_ids, connect)
    curation = await curator.curate(
        prev.brief,
        size,
        prev.lenses,
        prev.graph,
        prev.paintings,
        near,
        cards,
        client=client,
        refine={"feedback": req.feedback, "keep": keep, "current": prev.exhibit},
    )
    base = dict(
        brief=prev.brief,
        graph=prev.graph,
        lenses=prev.lenses,
        paintings=prev.paintings,
        failed_lenses=prev.failed_lenses,
        traces=None,
    )
    log("agent", "REFINE", f'"{req.feedback}" · {len(keep)} kept -> {len(curation.sections)} ideas')
    return curated(base, curation, prev.lenses)


async def build_exhibit(req: ExhibitRequest, connect=Tools.connect, client=None, progress=_quiet) -> ExhibitResponse:
    """progress(message) is called as each stage finishes (src/jobs.py shows it on the page)."""
    started = time.time()
    lens_names = req.lenses or available_lenses()
    progress(f"{len(lens_names)} lenses are reading the collection: {', '.join(lens_names)}")
    failed_traces: dict = {}
    runs, failed = await run_lenses(req, connect=connect, client=client, progress=progress, failed_traces=failed_traces)
    if not runs:
        raise RuntimeError("every lens failed: " + "; ".join(f"{k}: {v}" for k, v in failed.items()))
    lenses = {k: r.result for k, r in runs.items()}
    graph = merge(list(lenses.values()))
    paintings = {a: p for r in runs.values() for a, p in r.paintings.items()}
    use_models = models_available(req, client)

    # 3. Curate, or fall back to the rule
    response = dict(
        brief=req.brief,
        graph=graph,
        lenses=lenses,
        paintings=paintings,
        failed_lenses=failed,
        traces={**{k: r.trace for k, r in runs.items()}, **failed_traces} if req.debug else None,
    )
    curation = None
    if use_models:
        progress(
            f"The curator is organising {len(graph.artwork_ids)} paintings into ideas and choosing {req.exhibit_size}"
        )
        try:
            near, cards = await prepare(graph.artwork_ids, connect)
            curation = await curator.curate(
                req.brief, req.exhibit_size, lenses, graph, paintings, near, cards, client=client
            )
        except Exception as err:
            log("agent", "CURATOR", f"falling back to the rule: {type(err).__name__}: {err}", level="warning")
    if curation:
        result = curated(response, curation, lenses)
    else:
        exhibit = selection.choose(graph, paintings, req.exhibit_size)
        result = ExhibitResponse(
            **response,
            curated_by="rule",
            exhibit=exhibit,
            pairs=curator.unique_pairs([p for r in lenses.values() for p in r.pairs]),
        )

    log(
        "agent",
        "EXHIBIT",
        f'"{req.brief}" -> {len(graph.themes)} themes · {len(graph.artwork_ids)} candidates · '
        f"{len(graph.links)} links · "
        f"{len(result.sections)} sections · {len(result.pairs)} pairs · exhibit of {len(result.exhibit)} by the "
        f"{result.curated_by} in {duration(time.time() - started)}"
        + (f" ({len(failed)} lens{'es' if len(failed) > 1 else ''} failed)" if failed else ""),
    )
    return result
