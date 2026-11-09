"""Cross-linking: connect paintings to the themes of lenses that didn't find them. Owner: Moksha.

After the lenses run, each painting is linked only to its own lens's themes, so the graph is one cluster per lens.
Here a cheap model reads each painting's record and tags (no image: the lenses already looked) next to every
theme, and says which other themes it also belongs to, why, and on what evidence. Paintings go in small batches,
several at once. New links are marked added_by="orchestrator"; ones naming an unknown painting or theme, or
repeating a link the lenses already made, are dropped.

AGENT_CROSSLINK_MODEL  the model (default Haiku: this is many small, simple judgements)
AGENT_CROSSLINK        0 turns the step off (the exhibit is then chosen from the lenses' own links)
"""

import asyncio
import json
import os
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from polyhistor_schema import ConceptGraph, Evidence, PaintingLink
from polyhistor_schema.logging import log
from src import llm
from src.lens import CACHE, _inline_refs

MODEL = os.environ.get("AGENT_CROSSLINK_MODEL", "claude-haiku-5-5")
ENABLED = os.environ.get("AGENT_CROSSLINK", "1") == "1"
BATCH = 8            # paintings per request
PARALLEL = 4         # requests at once
PROMPT = Path(__file__).parent / "prompts" / "crosslink.md"


class NewLink(BaseModel):
    artwork_id: str
    theme_id: str
    strength: float = Field(ge=0.3, le=1)
    explanation: str
    evidence: list[Evidence] = Field(min_length=1)


class Links(BaseModel):
    links: list[NewLink]


SUBMIT = {"name": "submit_links", "description": "Submit every new painting-theme link you found (possibly none).",
          "input_schema": _inline_refs(Links.model_json_schema())}


async def crosslink(brief: str, graph: ConceptGraph, tools, client=None, model: str = MODEL) -> list[PaintingLink]:
    """New links between the graph's paintings and themes; tools must offer get_records (the MCP server does)."""
    client = client or llm.client()
    content, failed = await tools.call("get_records", {"artwork_ids": graph.artwork_ids})
    if failed:
        raise RuntimeError(f"get_records failed: {content[0].get('text', '')[:200]}")
    records = json.loads(content[0]["text"])
    themes = [{"theme_id": t.theme_id, "lens": t.lens, "name": t.name, "description": t.description}
              for t in graph.themes]
    existing = {(l.artwork_id, l.theme_id) for l in graph.links}
    linked = {}
    for l in graph.links:
        linked.setdefault(l.artwork_id, []).append(l.theme_id)
    # The brief and the themes are the same in every request: sent first, so they're cached after the first one
    system = [{"type": "text", "text": PROMPT.read_text()},
              {"type": "text", "text": f"Brief: {brief}\n\nThemes:\n{json.dumps(themes, ensure_ascii=False)}",
               "cache_control": CACHE}]
    gate = asyncio.Semaphore(PARALLEL)

    async def batch(rows: list[dict]) -> list[NewLink]:
        paintings = [{**r, "already_linked_to": linked.get(r["artwork_id"], [])} for r in rows]
        async with gate:
            response = await client.messages.create(
                model=model, max_tokens=4000, system=system, tools=[SUBMIT],
                tool_choice={"type": "tool", "name": "submit_links"},
                messages=[{"role": "user", "content": json.dumps(paintings, ensure_ascii=False)}])
        use = next(b for b in response.content if b.type == "tool_use")
        kept = []
        for raw in use.input.get("links", []) if isinstance(use.input, dict) else []:
            try:                 # one link out of format (e.g. strength 0 for "no link") is dropped on its own
                kept.append(NewLink(**raw))
            except (ValidationError, TypeError):
                pass
        return kept

    batches = [records[i:i + BATCH] for i in range(0, len(records), BATCH)]
    found = [link for links in await asyncio.gather(*(batch(b) for b in batches)) for link in links]
    known_paintings, known_themes = set(graph.artwork_ids), {t.theme_id for t in graph.themes}
    new = []
    for link in found:
        key = (link.artwork_id, link.theme_id)
        if link.artwork_id in known_paintings and link.theme_id in known_themes and key not in existing:
            existing.add(key)
            new.append(PaintingLink(**link.model_dump(), added_by="orchestrator"))
    lens_of = {t.theme_id: t.lens for t in graph.themes}
    across = sum(1 for l in new if lens_of[l.theme_id] not in {lens_of[t] for t in linked.get(l.artwork_id, [])})
    log("agent", "CROSSLINK", f"{len(records)} paintings × {len(themes)} themes in {len(batches)} requests -> "
        f"{len(new)} new links ({across} across lenses), {len(found) - len(new)} dropped")
    return new
