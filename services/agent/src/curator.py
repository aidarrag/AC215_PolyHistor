"""The curator: one strong-model call that turns the lenses' work into a sectioned exhibit. Owner: Moksha.

It is the one place where judgement happens (stage 3 of the orchestrator, docs/decisions.md). Sections, picks and
pairs depend on each other, so they are decided together in one call rather than three.

Input (dossier() gathers it, render() writes it out as text and images): the brief; each lens's full report (summary,
reasoning, themes with their rationale, its pairs and pair types); and every candidate painting with its card (record,
description, a small image), the paintings it looks like (CLIP image neighbours), and every link the lenses made to it,
each with its explanation and evidence. Connections across lenses are the curator's to find: sections join themes from
several lenses, bridges and pairs cross them. Its output is checked by code (check()): known ids, exactly the exhibit
size, one anchor per section, pair types from the lenses' lists, visual echoes only between image neighbours.
Variety (of artists, dates, looks) is asked for in the prompt, not checked: a brief about one artist or a narrow idea
should be allowed to fill the exhibit with it. One retry with the errors; if it still fails, the caller falls back to the rule (src/selection.py choose).

AGENT_CURATOR_MODEL   default Opus: one call per exhibit, and the judgement is what the exhibit stands on
AGENT_CURATOR_ATTEMPTS how many submissions before the rule takes over (default 2; 4 on Gemini, see llm.sh)
"""

import json
import os
from pathlib import Path

from polyhistor_schema import ConceptGraph, Evidence, LensResult, PaintingSummary, Pair, Pick, Section
from polyhistor_schema.logging import log
from pydantic import BaseModel, Field, ValidationError

from src import llm
from src.lens import _inline_refs, pair_type_definitions
from src.selection import scores

MODEL = os.environ.get("AGENT_CURATOR_MODEL") or ("claude-opus-5-5" if llm.PROVIDER == "anthropic" else llm.MODEL)
# How many times the curator may submit before the rule takes over: each try after the first gets the broken rules
# back as an error. 2 for Opus (one fix is enough); more for a small model that drops required fields (Gemini Flash)
ATTEMPTS = max(1, int(os.environ.get("AGENT_CURATOR_ATTEMPTS") or 2))
# A safety bound, not a budget: the curator reads the whole pool (4 lenses x 10-20 paintings, ~850 tokens each). Only a
# runaway run reaches it; then the rule's ranking decides who is shown, and a warning says so
MAX_CANDIDATES = 150
EVIDENCE_CHARS = 300
PROMPT = Path(__file__).parent / "prompts" / "curator.md"


class SubmittedBench(BaseModel):
    section_id: str
    artwork_ids: list[str]


class SubmittedPair(BaseModel):
    a: str
    b: str
    type: str = Field(description='One of the lenses\' pair types, e.g. "historical:counterpoint"')
    explanation: str
    evidence: list[Evidence] = Field(
        min_length=1,
        description="What supports it: what the lenses found (a link's "
        "explanation or evidence, quoted, with its kind), what you see in the two images "
        "(image), a source, or a fact you state",
    )


class Curation(BaseModel):
    argument: str
    sections: list[Section] = Field(min_length=1, max_length=5)
    picks: list[Pick]
    bench: list[SubmittedBench] = Field(default_factory=list)
    pairs: list[SubmittedPair] = Field(default_factory=list)


SUBMIT = {
    "name": "submit_exhibit",
    "description": "Submit the sectioned exhibit. Call this once.",
    "input_schema": _inline_refs(Curation.model_json_schema()),
}


def dossier(
    brief: str,
    size: int,
    lenses: dict[str, LensResult],
    graph: ConceptGraph,
    paintings: dict[str, PaintingSummary],
    neighbours: dict[str, list] | None = None,
    refine: dict | None = None,
) -> dict:
    """Everything the curator reads, as data (render() writes it out; check() tests the answer against it).
    neighbours: {id: [[other_id, cosine], ...]} from the image_neighbours tool. refine, when the user asks for changes:
    {"feedback", "keep", "current"} (kept and current paintings are always candidates)."""
    must = list(dict.fromkeys((refine or {}).get("keep", []) + (refine or {}).get("current", [])))
    ranked = list(dict.fromkeys(must + list(scores(graph))))  # only matters above MAX_CANDIDATES
    if len(ranked) > MAX_CANDIDATES:
        log(
            "agent",
            "CURATOR",
            f"{len(ranked)} candidates: showing the curator the rule's top {MAX_CANDIDATES}",
            level="warning",
        )
    shown = set(ranked[: max(MAX_CANDIDATES, len(must))])
    candidates = [a for a in dict.fromkeys(must + graph.artwork_ids) if a in shown]
    lens_of = {t.theme_id: t.lens for t in graph.themes}
    links: dict[str, list] = {}
    for l in sorted(graph.links, key=lambda l: -l.strength):
        links.setdefault(l.artwork_id, []).append(
            {
                "theme_id": l.theme_id,
                "lens": lens_of.get(l.theme_id, "?"),
                "strength": l.strength,
                "explanation": l.explanation,
                "evidence": [{"kind": e.kind, "detail": e.detail[:EVIDENCE_CHARS]} for e in l.evidence],
            }
        )
    return {
        "brief": brief,
        "exhibit_size": size,
        "lenses": {
            k: {
                "summary": r.summary,
                "reasoning": r.reasoning,
                "themes": [t.model_dump(include={"theme_id", "name", "description", "rationale"}) for t in r.themes],
                "pairs": [
                    {"a": p.a, "b": p.b, "type": p.type, "explanation": p.explanation}
                    for p in r.pairs
                    if p.a in shown and p.b in shown
                ],
            }
            for k, r in lenses.items()
        },
        "pair_types": {k: pair_type_definitions(k) for k in lenses},
        "themes": [{"theme_id": t.theme_id, "lens": t.lens} for t in graph.themes],
        "candidates": [
            {
                "artwork_id": a,
                "title": paintings[a].title if a in paintings else a,
                "artist": paintings[a].artist if a in paintings else None,
                "date": paintings[a].date if a in paintings else None,
                "links": links.get(a, []),
                "neighbours": [n[0] for n in (neighbours or {}).get(a, [])],
            }
            for a in candidates
        ],
        **({"refine": refine} if refine else {}),
    }


def cards_by_id(content: list[dict]) -> dict[str, list[dict]]:
    """get_cards' content (each painting's record as text, then its image) grouped by painting."""
    cards: dict[str, list[dict]] = {}
    current = None
    for block in content:
        if block.get("type") == "text":
            try:
                current = json.loads(block["text"])["artwork_id"]
            except (ValueError, KeyError, TypeError):
                continue
        if current:
            cards.setdefault(current, []).append(block)
    return cards


def render(d: dict, cards: dict[str, list[dict]] | None = None) -> list[dict]:
    """The dossier as the curator reads it: the brief and the lenses' reports as text, then each candidate (its card
    and image when we have them, what it looks like, every link with its evidence)."""
    cards = cards or {}
    head = [f"# Brief\n{d['brief']}\n\nMake an exhibit of {d['exhibit_size']} paintings."]
    if d.get("refine"):
        r = d["refine"]
        head.append(
            f"# Refine\nThe user saw the current exhibit ({', '.join(r['current'])}) and asks: "
            f'"{r["feedback"]}"\nKeep: {", ".join(r["keep"]) or "nothing in particular"}'
        )
    head.append("# The lenses' research")
    for lens, r in d["lenses"].items():
        lines = [f"## {lens}", r["summary"]]
        if r["reasoning"]:
            lines.append(f"How it read the brief: {r['reasoning']}")
        lines.append("Themes:")
        lines += [
            f"- `{t['theme_id']}` {t['name']}: {t['description']}"
            + (f" Why it answers the brief: {t['rationale']}" if t.get("rationale") else "")
            for t in r["themes"]
        ]
        lines.append("Pair types:")
        lines += [f"- `{k}`: {v}" for k, v in d["pair_types"].get(lens, {}).items()]
        if r["pairs"]:
            lines.append("Pairs it proposed:")
            lines += [f"- {p['a']} ↔ {p['b']} (`{p['type']}`): {p['explanation']}" for p in r["pairs"]]
        head.append("\n".join(lines))
    head.append(
        f"# The candidates ({len(d['candidates'])})\nEach: its card and image, the candidates it looks most "
        "like (compared by their images), then every link the lenses made to it, strongest first."
    )
    blocks = [{"type": "text", "text": "\n\n".join(head)}]
    for c in d["candidates"]:
        blocks.append(
            {
                "type": "text",
                "text": f"## {c['artwork_id']}: {c['title']}, {c['artist'] or 'unknown artist'}"
                f"{', ' + c['date'] if c['date'] else ''}",
            }
        )
        blocks += cards.get(c["artwork_id"], [])
        lines = [f"Looks like: {', '.join(c['neighbours'])}"] if c["neighbours"] else []
        lines.append("Links:")
        for l in c["links"]:
            ev = "; ".join(f'{e["kind"]}: "{e["detail"]}"' for e in l["evidence"])
            lines.append(
                f"- `{l['theme_id']}` ({l['lens']}, strength {l['strength']:.1f}): {l['explanation']} Evidence: {ev}"
            )
        blocks.append({"type": "text", "text": "\n".join(lines)})
    blocks[-1]["cache_control"] = {"type": "ephemeral"}  # the retry rereads it all at a tenth of the price
    return blocks


def check(c: Curation, d: dict, paintings: dict[str, PaintingSummary]) -> list[str]:
    """Every rule the result must follow; an empty list means it's usable."""
    errors = []
    size, ids = d["exhibit_size"], {x["artwork_id"] for x in d["candidates"]}
    themes = {t["theme_id"] for t in d["themes"]}
    types = {t for ts in d["pair_types"].values() for t in ts}  # the type names (keys) of every lens's list
    neighbours = {x["artwork_id"]: set(x["neighbours"]) for x in d["candidates"]}
    sections = {s.section_id: s for s in c.sections}
    picked = [p.artwork_id for p in c.picks]

    if len(picked) != size or len(set(picked)) != size:
        errors.append(f"pick exactly {size} different paintings (you picked {len(set(picked))})")
    errors += [f"{a} is not a candidate" for a in picked if a not in ids]
    for s in c.sections:
        mine = [p for p in c.picks if p.section_id == s.section_id]
        if sum(p.role == "anchor" for p in mine) != 1:
            errors.append(f"section {s.section_id} needs exactly one anchor")
        errors += [f"unknown theme {t} in {s.section_id}" for t in s.theme_ids if t not in themes]
    used = [t for s in c.sections for t in s.theme_ids]
    errors += [f"theme {t} is in more than one section" for t in set(used) if used.count(t) > 1]
    errors += [
        f"pick {p.artwork_id} names unknown section {p.section_id}" for p in c.picks if p.section_id not in sections
    ]
    shown = set(picked) | {a for b in c.bench for a in b.artwork_ids}
    for p in c.pairs:
        if p.type not in types:
            errors.append(f"pair type {p.type} is not one of the lenses' types")
        if p.a not in shown or p.b not in shown:
            errors.append(f"pair {p.a} ↔ {p.b}: both paintings must be in the picks or the bench")
        if p.type == "visual:echo" and p.b not in neighbours.get(p.a, set()) and p.a not in neighbours.get(p.b, set()):
            errors.append(f"visual:echo {p.a} ↔ {p.b}: they are not image neighbours")
    errors += [f"bench {b.section_id}: {a} is not a candidate" for b in c.bench for a in b.artwork_ids if a not in ids]
    errors += [
        f"{a} must stay in the exhibit (the user kept it)"
        for a in (d.get("refine") or {}).get("keep", [])
        if a not in picked
    ]
    return errors


async def curate(
    brief: str,
    size: int,
    lenses: dict[str, LensResult],
    graph: ConceptGraph,
    paintings: dict[str, PaintingSummary],
    neighbours: dict[str, list] | None = None,
    cards: dict[str, list[dict]] | None = None,
    client=None,
    model: str = MODEL,
    refine: dict | None = None,
) -> Curation:
    """The checked curation; raises RuntimeError if it still breaks the rules after one retry. cards: each painting's
    record and image (cards_by_id of the get_cards tool); without them the curator reads titles only."""
    client = client or llm.client()
    d = dossier(brief, size, lenses, graph, paintings, neighbours, refine)
    system = PROMPT.read_text().replace("{{exhibit_size}}", str(size))
    messages = [{"role": "user", "content": render(d, cards)}]
    for attempt in range(1, ATTEMPTS + 1):
        # tool_choice stays "auto": Opus models refuse a forced tool call; the prompt asks for submit_exhibit, and an
        # answer without it counts as a failed attempt. The reply's limit and anything else the provider needs come
        # from llm: 16,000 with Anthropic; more for Gemini, whose thinking would use up the reply before the answer
        response = await client.messages.create(
            model=model,
            max_tokens=llm.curator_max_tokens(),
            system=system,
            tools=[SUBMIT],
            messages=messages,
            **llm.curator_options(),
        )
        use = next((b for b in response.content if b.type == "tool_use"), None)
        if use is None:
            log("agent", "CURATOR", f"attempt {attempt} answered without submit_exhibit", level="warning")
            messages += [
                {"role": "assistant", "content": response.content},
                {"role": "user", "content": "Call submit_exhibit with the exhibit now."},
            ]
            errors = ["no submit_exhibit call"]
            continue
        try:
            curation = Curation(**use.input)
            errors = check(curation, d, paintings)
        except ValidationError as err:
            errors = [str(err)[:1500]]
        if not errors:
            log(
                "agent",
                "CURATOR",
                f"{len(curation.sections)} sections · {size} picks · {len(curation.pairs)} new "
                f"pairs" + (f" (after {attempt - 1} fix{'es' if attempt > 2 else ''})" if attempt > 1 else ""),
            )
            return curation
        log(
            "agent",
            "CURATOR",
            f"attempt {attempt} broke {len(errors)} rules: {'; '.join(errors)[:300]}",
            level="warning",
        )
        messages += [
            {"role": "assistant", "content": response.content},
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": use.id,
                        "is_error": True,
                        "content": "Fix these and submit again:\n- " + "\n- ".join(errors),
                    }
                ],
            },
        ]
    raise RuntimeError(f"curator broke the rules {ATTEMPTS} times: {'; '.join(errors)[:300]}")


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
