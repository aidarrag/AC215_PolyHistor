"""One lens sub-agent: a brief in, a LensResult out. Owner: Moksha (each lens's prompt: its own owner).

The loop (the same for every lens; only the prompt differs):
  1. Claude gets the instructions (prompts/common.md + prompts/<lens>.md), the brief, and the tools.
  2. It calls tools: searches, exact lookups, reading paintings (with their images), more-like-this.
     We run the calls it asks for (several at once if it asks for several) and send back the results.
  3. When it's done it calls submit_result with its themes and links. We check that answer against the
     shared format; if it's wrong, the errors go back to Claude to fix.
  4. Links to paintings it never saw in a tool result (an invented artwork_id) are dropped.

MAX_TURNS bounds a run: on the last turns Claude must submit what it has.
"""

import asyncio
import json
import re
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from polyhistor_schema import Evidence, ExhibitRequest, LensResult, PaintingLink, Theme
from polyhistor_schema.logging import log
from src import llm

PROMPTS = Path(__file__).parent / "prompts"
SHARED_PROMPTS = {"common", "orchestrator"}   # prompt files that aren't lenses
MAX_TURNS = 12


def available_lenses() -> list[str]:
    """Every prompts/<lens>.md is a lens: adding a lens means adding a file."""
    return sorted(p.stem for p in PROMPTS.glob("*.md") if p.stem not in SHARED_PROMPTS)


def system_prompt(lens: str, req: ExhibitRequest) -> str:
    text = (PROMPTS / "common.md").read_text() + "\n\n" + (PROMPTS / f"{lens}.md").read_text()
    for key, value in {"lens": lens, "exhibit_size": req.exhibit_size, "max_turns": MAX_TURNS}.items():
        text = text.replace("{{" + key + "}}", str(value))
    return text


def brief_message(req: ExhibitRequest) -> str:
    years = ""
    if req.filters.date_from is not None or req.filters.date_to is not None:
        years = f"\nYears: {req.filters.date_from or '…'} to {req.filters.date_to or '…'} (pass them to the search tools)"
    return f"Brief: {req.brief}{years}\nThe exhibit will have about {req.exhibit_size} paintings."


# ---------------------------------------------------------------------------- what Claude submits
class SubmittedTheme(BaseModel):
    name: str = Field(description="Short, specific: \"Haussmann's boulevards\", not \"the city\"")
    description: str = Field(description="One or two sentences: what the theme is and why it matters for the brief")
    queries: list[str] = Field(default_factory=list, description="The searches and lookups you ran for it")


class SubmittedLink(BaseModel):
    artwork_id: str = Field(description="Exactly as a tool returned it, e.g. \"aic:20684\"")
    theme: str = Field(description="The name of one of your themes, exactly as written there")
    strength: float = Field(ge=0, le=1, description="1 = the painting embodies the theme; 0.3 = a loose connection")
    explanation: str = Field(description="One or two sentences a curator could put on a wall label")
    evidence: list[Evidence] = Field(min_length=1)


class Submission(BaseModel):
    summary: str = Field(description="Two or three sentences: what this lens found in the brief")
    themes: list[SubmittedTheme] = Field(min_length=1)
    links: list[SubmittedLink]


def _inline_refs(schema: dict) -> dict:
    """Pydantic's JSON schema with every $ref replaced by its definition (one self-contained schema for the tool)."""
    defs = schema.pop("$defs", {})

    def resolve(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return resolve(defs[node["$ref"].split("/")[-1]])
            return {k: resolve(v) for k, v in node.items()}
        return [resolve(v) for v in node] if isinstance(node, list) else node
    return resolve(schema)


SUBMIT_TOOL = {
    "name": "submit_result",
    "description": "Submit your finished themes and painting links. Call this once, at the end.",
    "input_schema": _inline_refs(Submission.model_json_schema()),
}

ARTWORK_ID = re.compile(r'"artwork_id":\s*"([^"]+)"')


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def to_result(lens: str, sub: Submission, seen: set[str]) -> tuple[LensResult, list[str]]:
    """The submission in the shared format, with theme ids; links to unseen paintings or unknown themes dropped."""
    themes = [Theme(theme_id=f"{lens}:{slug(t.name)}", lens=lens, name=t.name, description=t.description,
                    queries=t.queries) for t in sub.themes]
    by_name = {t.name.lower(): t.theme_id for t in themes}
    links, dropped = [], []
    for link in sub.links:
        theme_id = by_name.get(link.theme.lower())
        if link.artwork_id not in seen or theme_id is None:
            dropped.append(f"{link.artwork_id} → {link.theme}")
            continue
        links.append(PaintingLink(artwork_id=link.artwork_id, theme_id=theme_id, strength=link.strength,
                                  explanation=link.explanation, evidence=link.evidence))
    return LensResult(lens=lens, summary=sub.summary, themes=themes, links=links), dropped


# ---------------------------------------------------------------------------- the loop
async def run_lens(lens: str, req: ExhibitRequest, tools, client=None, model: str = llm.MODEL,
                   max_turns: int = MAX_TURNS) -> LensResult:
    """tools: anything with definitions() and async call(name, args) (McpTools, or a fake in tests)."""
    client = client or llm.client()
    system = system_prompt(lens, req)
    tool_defs = tools.definitions() + llm.server_tools() + [SUBMIT_TOOL]
    messages = [{"role": "user", "content": brief_message(req)}]
    seen: set[str] = set()
    tokens = {"in": 0, "out": 0}
    log("agent", "LENS", f"{lens}: started on \"{req.brief}\"")

    for turn in range(1, max_turns + 1):
        must_submit = turn >= max_turns - 1
        response = await client.messages.create(
            model=model, max_tokens=llm.MAX_TOKENS, system=system, tools=tool_defs, messages=messages,
            **({"tool_choice": {"type": "tool", "name": "submit_result"}} if must_submit else {}))
        tokens["in"] += response.usage.input_tokens
        tokens["out"] += response.usage.output_tokens
        messages.append({"role": "assistant", "content": response.content})
        if response.stop_reason == "pause_turn":   # a long server-side web search: let it continue
            continue

        uses = [b for b in response.content if b.type == "tool_use"]
        if not uses:
            messages.append({"role": "user", "content": "Use the tools, then call submit_result with your result."})
            continue

        for use in uses:
            if use.name == "submit_result":
                try:
                    result, dropped = to_result(lens, Submission(**use.input), seen)
                except ValidationError:
                    continue   # answered below, with the errors, like every other tool call
                log("agent", "LENS", f"{lens}: done in {turn} turns · {len(result.themes)} themes · "
                    f"{len(result.links)} links · {len({l.artwork_id for l in result.links})} paintings · "
                    f"{tokens['in']:,} tokens in, {tokens['out']:,} out"
                    + (f"\ndropped (painting never returned by a tool, or unknown theme): {', '.join(dropped)}"
                       if dropped else ""))
                return result

        log("agent", "TOOLS", f"{lens}: turn {turn}: " + " · ".join(_describe(u) for u in uses))
        results = await asyncio.gather(*(_answer(u, tools, seen) for u in uses))
        messages.append({"role": "user", "content": list(results)})

    raise RuntimeError(f"{lens}: no valid result after {max_turns} turns")


async def _answer(use, tools, seen: set[str]) -> dict:
    """The tool_result for one tool call: the tool's output, or why it failed."""
    if use.name == "submit_result":
        try:
            Submission(**use.input)
            content, failed = "Submitted.", False
        except ValidationError as err:
            content, failed = f"Your submission doesn't match the format; fix these and submit again:\n{err}", True
        return {"type": "tool_result", "tool_use_id": use.id, "content": content, "is_error": failed}
    try:
        content, failed = await tools.call(use.name, use.input)
    except Exception as err:   # the tool server itself failed: tell Claude, don't crash the lens
        content, failed = [{"type": "text", "text": f"Tool failed: {err}"}], True
    for block in content:
        if block["type"] == "text":
            seen.update(ARTWORK_ID.findall(block["text"]))
    return {"type": "tool_result", "tool_use_id": use.id, "content": content, "is_error": failed}


def _describe(use) -> str:
    if use.name == "submit_result":
        return "submit_result (not in the format: sent back with the errors)"
    args = ", ".join(f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in use.input.items())
    return f"{use.name}({args})"
