"""The curator: one strong-model call that turns the lenses' work into a sectioned exhibit. Owner: Moksha.

It is the one place where judgement happens (stage 3 of the orchestrator, docs/decisions.md). Sections, picks and
pairs depend on each other, so they are decided together in one call rather than three. Its input is a dossier built
by code: the brief, each lens's reasoning, every theme, the candidates with their criteria (src/selection.py), the
lenses' pairs and each lens's pair types (from its prompt file). Its output is checked by code (check()): known ids,
exactly the exhibit size, slots that add up, one anchor per section, at most 2 works per artist, pair types from the
lenses' lists, visual echoes only between image neighbours. One retry with the errors; if it still fails, the caller
falls back to the rule (src/selection.py choose).

AGENT_CURATOR_MODEL   default Opus: one call per exhibit, and the judgement is what the exhibit stands on
"""

import json
import os
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from polyhistor_schema import ConceptGraph, Evidence, LensResult, Pair, PaintingCriteria, PaintingSummary, Pick, Section
from polyhistor_schema.logging import log
from src import llm
from src.lens import _inline_refs, pair_type_definitions, pair_types
from src.selection import MAX_PER_ARTIST

MODEL = os.environ.get("AGENT_CURATOR_MODEL", "claude-opus-5-5")
MAX_CANDIDATES = 40
PROMPT = Path(__file__).parent / "prompts" / "curator.md"


class SubmittedBench(BaseModel):
    section_id: str
    artwork_ids: list[str]


class SubmittedPair(BaseModel):
    a: str
    b: str
    type: str = Field(description="One of the lenses' pair types, e.g. \"historical:counterpoint\"")
    explanation: str
    evidence: list[Evidence] = Field(min_length=1, description="What supports it: what the lenses found (a candidate's "
                                     "`best` explanation, quoted, with its kind), a source, or a fact you state")


class Curation(BaseModel):
    argument: str
    weights: dict[str, float] = Field(description="Per lens: how much the brief calls for it")
    sections: list[Section] = Field(min_length=1, max_length=5)
    picks: list[Pick]
    bench: list[SubmittedBench] = Field(default_factory=list)
    pairs: list[SubmittedPair] = Field(default_factory=list)


SUBMIT = {"name": "submit_exhibit", "description": "Submit the sectioned exhibit. Call this once.",
          "input_schema": _inline_refs(Curation.model_json_schema())}


def dossier(brief: str, size: int, lenses: dict[str, LensResult], graph: ConceptGraph,
            paintings: dict[str, PaintingSummary], criteria: dict[str, PaintingCriteria],
            scores: dict[str, float], refine: dict | None = None) -> dict:
    """What the curator reads: compact, so ~40 candidates fit in a few thousand tokens. refine, when the user asks for
    changes: {"feedback", "keep", "current"} (kept and current paintings are always among the candidates)."""
    must = list(dict.fromkeys((refine or {}).get("keep", []) + (refine or {}).get("current", [])))
    candidates = list(dict.fromkeys(must + list(scores)))[:max(MAX_CANDIDATES, len(must))]
    links: dict[str, list] = {}
    for l in graph.links:
        links.setdefault(l.artwork_id, []).append([l.theme_id, l.strength, l.support])
    # Each candidate's strongest link that a lens made itself (it researched the painting and looked at the image):
    # what the curator builds its reasons and pairs on, since it sees no images or descriptions itself
    best = {}
    for l in sorted((l for l in graph.links if l.added_by == "lens"), key=lambda l: -l.strength):
        best.setdefault(l.artwork_id, {"theme_id": l.theme_id, "explanation": l.explanation,
                                       "evidence": sorted({e.kind for e in l.evidence})})
    return {
        "brief": brief, "exhibit_size": size,
        "lenses": {k: {"summary": r.summary, "reasoning": r.reasoning} for k, r in lenses.items()},
        "pair_types": {k: pair_type_definitions(k) for k in lenses},
        "themes": [{"theme_id": t.theme_id, "lens": t.lens, "name": t.name, "description": t.description}
                   for t in graph.themes],
        "candidates": [{"artwork_id": a, "title": paintings[a].title if a in paintings else a,
                        "artist": paintings[a].artist if a in paintings else None,
                        "date": paintings[a].date if a in paintings else None,
                        "links": links.get(a, []), "best": best.get(a), "criteria": criteria[a].model_dump()}
                       for a in candidates if a in criteria],
        "lens_pairs": [{"a": p.a, "b": p.b, "type": p.type, "explanation": p.explanation}
                       for r in lenses.values() for p in r.pairs if p.a in candidates and p.b in candidates],
        **({"refine": refine} if refine else {}),
    }


def check(c: Curation, d: dict, paintings: dict[str, PaintingSummary]) -> list[str]:
    """Every rule the result must follow; an empty list means it's usable."""
    errors = []
    size, ids = d["exhibit_size"], {x["artwork_id"] for x in d["candidates"]}
    themes = {t["theme_id"] for t in d["themes"]}
    types = {t for ts in d["pair_types"].values() for t in ts}   # the type names (keys) of every lens's list
    neighbours = {x["artwork_id"]: set(x["criteria"]["neighbours"]) for x in d["candidates"]}
    sections = {s.section_id: s for s in c.sections}
    picked = [p.artwork_id for p in c.picks]

    if len(picked) != size or len(set(picked)) != size:
        errors.append(f"pick exactly {size} different paintings (you picked {len(set(picked))})")
    errors += [f"{a} is not a candidate" for a in picked if a not in ids]
    if sum(s.slots for s in c.sections) != size:
        errors.append(f"section slots must add up to {size}")
    for s in c.sections:
        mine = [p for p in c.picks if p.section_id == s.section_id]
        if len(mine) != s.slots:
            errors.append(f"section {s.section_id} has {s.slots} slots but {len(mine)} picks")
        if sum(p.role == "anchor" for p in mine) != 1:
            errors.append(f"section {s.section_id} needs exactly one anchor")
        errors += [f"unknown theme {t} in {s.section_id}" for t in s.theme_ids if t not in themes]
    used = [t for s in c.sections for t in s.theme_ids]
    errors += [f"theme {t} is in more than one section" for t in set(used) if used.count(t) > 1]
    errors += [f"pick {p.artwork_id} names unknown section {p.section_id}" for p in c.picks if p.section_id not in sections]
    by_artist: dict[str, int] = {}
    for a in picked:
        artist = paintings[a].artist if a in paintings else None
        if artist:
            by_artist[artist] = by_artist.get(artist, 0) + 1
    errors += [f"{n} works by {artist}: at most {MAX_PER_ARTIST}" for artist, n in by_artist.items() if n > MAX_PER_ARTIST]
    shown = set(picked) | {a for b in c.bench for a in b.artwork_ids}
    for p in c.pairs:
        if p.type not in types:
            errors.append(f"pair type {p.type} is not one of the lenses' types")
        if p.a not in shown or p.b not in shown:
            errors.append(f"pair {p.a} ↔ {p.b}: both paintings must be in the picks or the bench")
        if p.type == "visual:echo" and p.b not in neighbours.get(p.a, set()) and p.a not in neighbours.get(p.b, set()):
            errors.append(f"visual:echo {p.a} ↔ {p.b}: they are not image neighbours")
    errors += [f"bench {b.section_id}: {a} is not a candidate" for b in c.bench for a in b.artwork_ids if a not in ids]
    errors += [f"{a} must stay in the exhibit (the user kept it)" for a in (d.get("refine") or {}).get("keep", [])
               if a not in picked]
    return errors


async def curate(brief: str, size: int, lenses: dict[str, LensResult], graph: ConceptGraph,
                 paintings: dict[str, PaintingSummary], criteria: dict[str, PaintingCriteria],
                 scores: dict[str, float], client=None, model: str = MODEL, refine: dict | None = None) -> Curation:
    """The checked curation; raises RuntimeError if it still breaks the rules after one retry."""
    client = client or llm.client()
    d = dossier(brief, size, lenses, graph, paintings, criteria, scores, refine)
    system = PROMPT.read_text().replace("{{exhibit_size}}", str(size))
    messages = [{"role": "user", "content": json.dumps(d, ensure_ascii=False)}]
    for attempt in (1, 2):
        # tool_choice stays "auto": Opus models refuse a forced tool call; the prompt asks for submit_exhibit, and an
        # answer without it counts as a failed attempt
        response = await client.messages.create(model=model, max_tokens=16000, system=system, tools=[SUBMIT],
                                                messages=messages)
        use = next((b for b in response.content if b.type == "tool_use"), None)
        if use is None:
            log("agent", "CURATOR", f"attempt {attempt} answered without submit_exhibit", level="warning")
            messages += [{"role": "assistant", "content": response.content},
                         {"role": "user", "content": "Call submit_exhibit with the exhibit now."}]
            errors = ["no submit_exhibit call"]
            continue
        try:
            curation = Curation(**use.input)
            errors = check(curation, d, paintings)
        except ValidationError as err:
            errors = [str(err)[:1500]]
        if not errors:
            log("agent", "CURATOR", f"{len(curation.sections)} sections · {size} picks · {len(curation.pairs)} new "
                f"pairs" + (" (after one fix)" if attempt == 2 else ""))
            return curation
        log("agent", "CURATOR", f"attempt {attempt} broke {len(errors)} rules: {'; '.join(errors)[:300]}",
            level="warning")
        messages += [{"role": "assistant", "content": response.content},
                     {"role": "user", "content": [{"type": "tool_result", "tool_use_id": use.id, "is_error": True,
                                                   "content": "Fix these and submit again:\n- " + "\n- ".join(errors)}]}]
    raise RuntimeError(f"curator broke the rules twice: {'; '.join(errors)[:300]}")


def unique_pairs(pairs: list[Pair]) -> list[Pair]:
    """One pair per two paintings and type, in either order: the first proposal wins (the lenses come first, so a
    curator pair repeating a lens's is dropped). The same two paintings with a different type is another relation."""
    seen, out = set(), []
    for p in pairs:
        key = (frozenset((p.a, p.b)), p.type)
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def pairs_shown(curation: Curation, lenses: dict[str, LensResult]) -> list[Pair]:
    """The lenses' pairs and the curator's, among the exhibit and the bench, without repeats."""
    shown = {p.artwork_id for p in curation.picks} | {a for b in curation.bench for a in b.artwork_ids}
    lens_pairs = [p for r in lenses.values() for p in r.pairs if p.a in shown and p.b in shown]
    return unique_pairs(lens_pairs + [Pair(**p.model_dump(), proposed_by="curator") for p in curation.pairs])


def normalized(weights: dict[str, float], lenses: list[str]) -> dict[str, float]:
    w = {k: max(float(weights.get(k, 0)), 0.0) for k in lenses}
    total = sum(w.values())
    return {k: round(v / total, 3) for k, v in w.items()} if total else {}
