"""One lens sub-agent: a brief in, a LensResult out. Owner: Moksha (each lens's prompt: its own owner).

The loop (the same for every lens; only the prompt differs):
  1. Claude gets the instructions (prompts/common.md + prompts/<lens>.md), the brief, and the tools.
  2. It says what it's looking for and calls tools: searches, exact lookups, reading paintings (with their images),
     more-like-this. We run the calls it asks for (several at once if it asks for several) and send back the results.
  3. When it's done it calls submit_result with its reasoning, themes and links. We check that answer against the
     shared format; if it's wrong, the errors go back to Claude to fix.
  4. Links to paintings it never saw in a tool result (an invented artwork_id) are dropped.

Prompt caching: every turn resends the whole conversation, so the unchanged start of it (tools, instructions,
earlier turns) is marked cacheable and re-read at about a tenth of the input price (see _cacheable).

Every tool call is recorded by the code (LensResult.tool_calls), and every turn (what Claude said, what it called,
what came back) goes into a LensRun's trace: the agent viewer (services/agent/viewer/) shows it.
MAX_TURNS bounds a run: on the last FORCED_TURNS turns Claude must submit what it has.

Why a lens can fail, and what guards against it: a reply's thinking and its submit_result share llm.MAX_TOKENS. A full
submission is ~6k tokens and thinking before it can add as much again; a reply cut at the limit arrives as valid JSON
with its last fields missing (links first). So: the caps (MAX_LINKS, MAX_EVIDENCE) keep submissions small; a cut reply
is answered "submit again, briefly"; forced turns don't think, so their submission fits; and there are three of them,
so a cut still has two retries. Each turn logs its stop reason and tokens (TURN), a cut reply what it held (CUT), a
rejected submission its errors and contents (REJECTED); a lens that fails raises LensFailed with its trace.
"""

import asyncio
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from polyhistor_schema import (
    Evidence,
    ExhibitRequest,
    LensResult,
    PaintingLink,
    PaintingSummary,
    Pair,
    Theme,
    ToolCall,
    TraceTurn,
)
from polyhistor_schema.logging import log
from pydantic import BaseModel, Field, ValidationError

from src import llm

PROMPTS = Path(__file__).parent / "prompts"
SHARED_PROMPTS = {"common", "orchestrator", "curator"}  # prompt files that aren't lenses
ORCHESTRATOR_TOOLS = {"get_cards", "image_neighbours"}  # tools only the orchestrator uses; lenses don't see them
MAX_TURNS = 12
FORCED_TURNS = 3  # the last 3 turns must submit: a submission cut at MAX_TOKENS on the first still has two retries
MAX_LINKS = 15  # a submission's size is mostly its links: these two caps keep it well under MAX_TOKENS
MAX_EVIDENCE = 2  # (llm.py). Asked for in the schema; extra links (the weakest) and evidence are dropped, not
# rejected, so a long submission never costs a turn
TRACE_RESULT_CHARS = 3000  # a tool result as kept in the trace


def available_lenses() -> list[str]:
    """Every prompts/<lens>.md is a lens: adding a lens means adding a file."""
    return sorted(p.stem for p in PROMPTS.glob("*.md") if p.stem not in SHARED_PROMPTS)


def pair_type_definitions(lens: str) -> dict[str, str]:
    """The lens's painting-pair vocabulary, from the "**Pair types**" paragraph of its prompt file (its owner edits it):
    each `<lens>:<type>` named there, with the definition in brackets after it. The curator types cross-lens pairs
    from the same lists, definitions included."""
    text = (PROMPTS / f"{lens}.md").read_text()
    section = text.split("**Pair types**", 1)[1] if "**Pair types**" in text else ""
    found = re.findall(rf"`({re.escape(lens)}:[a-z-]+)`\s*(?:\(([^)]*)\))?", section)
    return {t: d.strip() for t, d in dict(reversed(found)).items()} if found else {}


def pair_types(lens: str) -> list[str]:
    return list(pair_type_definitions(lens))


def system_prompt(lens: str, req: ExhibitRequest) -> str:
    text = (PROMPTS / "common.md").read_text() + "\n\n" + (PROMPTS / f"{lens}.md").read_text()
    for key, value in {
        "lens": lens,
        "exhibit_size": req.exhibit_size,
        "max_turns": MAX_TURNS,
        "max_links": MAX_LINKS,
    }.items():
        text = text.replace("{{" + key + "}}", str(value))
    return text


def brief_message(req: ExhibitRequest) -> str:
    years = ""
    if req.filters.date_from is not None or req.filters.date_to is not None:
        years = (
            f"\nYears: {req.filters.date_from or '…'} to {req.filters.date_to or '…'} (pass them to the search tools)"
        )
    return f"Brief: {req.brief}{years}\nThe exhibit will have about {req.exhibit_size} paintings."


# ---------------------------------------------------------------------------- what Claude submits
class SubmittedTheme(BaseModel):
    name: str = Field(
        description='Short and specific, readable by a visitor: "Haussmann\'s boulevards", not "the city"'
    )
    description: str = Field(description="One or two sentences: what the theme is")
    rationale: str = Field(description="One or two sentences: why this theme answers the brief, from your lens")


class SubmittedLink(BaseModel):
    artwork_id: str = Field(description='Exactly as a tool returned it, e.g. "aic:20684"')
    theme: str = Field(description="The name of one of your themes, exactly as written there")
    strength: float = Field(ge=0, le=1, description="1 = the painting embodies the theme; 0.3 = a loose connection")
    explanation: str = Field(description="One sentence a curator could put on a wall label")
    evidence: list[Evidence] = Field(
        min_length=1, description=f"One or two pieces, the strongest first (at most {MAX_EVIDENCE} are kept)"
    )


class SubmittedPair(BaseModel):
    a: str = Field(description="artwork_id of one of the paintings you linked")
    b: str = Field(description="artwork_id of another painting you linked")
    type: str = Field(description='One of your lens\'s pair types, e.g. "artist:influence"')
    explanation: str = Field(description="One sentence: what the two say together")
    evidence: list[Evidence] = Field(min_length=1, description=f"One or two pieces (at most {MAX_EVIDENCE} are kept)")


class Submission(BaseModel):
    reasoning: str = Field(
        description="One paragraph: how you read the brief through your lens, the ideas you "
        "considered, why you chose these themes over others, and what the "
        "collection lacked"
    )
    summary: str = Field(description="Two or three sentences: what this lens found")
    themes: list[SubmittedTheme] = Field(min_length=1)
    links: list[SubmittedLink] = Field(
        description=f"At most {MAX_LINKS}, your strongest (beyond {MAX_LINKS} the weakest are dropped)"
    )
    pairs: list[SubmittedPair] = Field(
        default_factory=list, max_length=5, description="Up to 5 strong painting pairs among your links; none is fine"
    )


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


UNSUPPORTED = {
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minLength",
    "maxLength",
    "minItems",
    "maxItems",
}


def strict_schema(schema: dict) -> dict:
    """The schema as strict tool use wants it: additionalProperties false on every object, and without the
    constraints it doesn't support (Submission(**input) still checks those, below)."""
    if isinstance(schema, dict):
        out = {k: strict_schema(v) for k, v in schema.items() if k not in UNSUPPORTED}
        if out.get("type") == "object":
            out["additionalProperties"] = False
        return out
    return [strict_schema(v) for v in schema] if isinstance(schema, list) else schema


# strict: the API guarantees the call matches the schema. Without it a small model leaves fields out (links, a
# pair's evidence), each attempt costs a turn, and a lens can run out of turns before it submits.
SUBMIT_TOOL = {
    "name": "submit_result",
    "description": "Submit your reasoning, themes and painting links. Call this once, at the end.",
    "input_schema": strict_schema(_inline_refs(Submission.model_json_schema())),
    "strict": True,
}


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


class LensFailed(RuntimeError):
    """A lens that ran out of turns without a valid submission. Carries its trace, so a failed run can be read."""

    def __init__(self, message: str, trace: list[TraceTurn]):
        super().__init__(message)
        self.trace = trace


def submission_shape(data: dict) -> str:
    """What a submit_result call actually contained, in one line: the counts and the parts that break the limits
    the strict schema can't carry (empty themes, links or pairs without evidence, more than 5 pairs, strength
    outside 0-1). For the log: the model's own account of its mistake is not reliable."""
    if not isinstance(data, dict):
        return f"not an object: {type(data).__name__}"
    themes, links, pairs = (data.get(k) if isinstance(data.get(k), list) else [] for k in ("themes", "links", "pairs"))
    no_ev = sum(1 for l in links if isinstance(l, dict) and not l.get("evidence"))
    bad_strength = sum(
        1
        for l in links
        if isinstance(l, dict) and isinstance(l.get("strength"), (int, float)) and not 0 <= l["strength"] <= 1
    )
    pairs_no_ev = sum(1 for p in pairs if isinstance(p, dict) and not p.get("evidence"))
    parts = [f"{len(themes)} themes", f"{len(links)} links", f"{len(pairs)} pairs"]
    parts += [f"{no_ev} links without evidence"] * bool(no_ev) + [f"{bad_strength} strengths outside 0-1"] * bool(
        bad_strength
    )
    parts += [f"{pairs_no_ev} pairs without evidence"] * bool(pairs_no_ev)
    extra = sorted(set(data) - {"reasoning", "summary", "themes", "links", "pairs"})
    if extra:
        parts.append(f"unexpected keys {extra}")
    return ", ".join(parts)


def validation_summary(err: ValidationError, limit: int = 6) -> str:
    """The Pydantic errors in one line: where and what, e.g. 'themes: List should have at least 1 item'."""
    items = [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in err.errors()]
    more = f" (+{len(items) - limit} more)" if len(items) > limit else ""
    return f"{len(items)} error{'s' * (len(items) != 1)}: " + "; ".join(items[:limit]) + more


@dataclass
class LensRun:
    """Everything one lens produced: its result, plus what it saw and did (for the response and the viewer)."""

    result: LensResult
    trace: list[TraceTurn]
    paintings: dict[str, PaintingSummary] = field(default_factory=dict)


def to_result(lens: str, sub: Submission, seen: dict, calls: list[ToolCall]) -> tuple[LensResult, list[str]]:
    """The submission in the shared format, with theme ids; links to unseen paintings or unknown themes dropped, and
    the caps applied: the MAX_LINKS strongest links (in the order submitted), MAX_EVIDENCE pieces of evidence each."""
    themes = [
        Theme(
            theme_id=f"{lens}:{slug(t.name)}", lens=lens, name=t.name, description=t.description, rationale=t.rationale
        )
        for t in sub.themes
    ]
    by_name = {t.name.lower(): t.theme_id for t in themes}
    links, dropped = [], []
    for link in sub.links:
        theme_id = by_name.get(link.theme.lower())
        if link.artwork_id not in seen or theme_id is None:
            dropped.append(f"{link.artwork_id} → {link.theme}")
            continue
        links.append(
            PaintingLink(
                artwork_id=link.artwork_id,
                theme_id=theme_id,
                strength=link.strength,
                explanation=link.explanation,
                evidence=link.evidence[:MAX_EVIDENCE],
            )
        )
    if len(links) > MAX_LINKS:
        keep = set(sorted(range(len(links)), key=lambda i: -links[i].strength)[:MAX_LINKS])  # stable: ties keep order
        dropped += [
            f"{l.artwork_id} → {l.theme_id} (over {MAX_LINKS} links)" for i, l in enumerate(links) if i not in keep
        ]
        links = [l for i, l in enumerate(links) if i in keep]
    linked, types = {l.artwork_id for l in links}, set(pair_types(lens))
    pairs = []
    for p in sub.pairs:  # both paintings must be among its kept links, and the type from its own list
        if p.a in linked and p.b in linked and p.a != p.b and p.type in types:
            pairs.append(
                Pair(**p.model_dump(exclude={"evidence"}), evidence=p.evidence[:MAX_EVIDENCE], proposed_by=lens)
            )
        else:
            dropped.append(f"pair {p.a} ↔ {p.b} ({p.type})")
    return LensResult(
        lens=lens,
        summary=sub.summary,
        reasoning=sub.reasoning,
        themes=themes,
        links=links,
        pairs=pairs,
        tool_calls=calls,
    ), dropped


# ---------------------------------------------------------------------------- the loop
async def run_lens(
    lens: str, req: ExhibitRequest, tools, client=None, model: str = llm.MODEL, max_turns: int = MAX_TURNS
) -> LensRun:
    """tools: anything with definitions() and async call(name, args) (src.tools.Tools, or a fake in tests)."""
    client = client or llm.client()
    system = system_prompt(lens, req)
    tool_defs = (
        [t for t in tools.definitions() if t["name"] not in ORCHESTRATOR_TOOLS] + llm.server_tools() + [SUBMIT_TOOL]
    )
    tool_defs[-1] = {**tool_defs[-1], "cache_control": CACHE}  # cache the tools ...
    system_blocks = [{"type": "text", "text": system, "cache_control": CACHE}]  # ... and the instructions
    messages = [{"role": "user", "content": [{"type": "text", "text": brief_message(req)}]}]
    seen: dict[str, PaintingSummary] = {}  # every painting a tool returned
    calls: list[ToolCall] = []
    trace: list[TraceTurn] = []
    tokens = {"in": 0, "out": 0, "cached": 0}
    log("agent", "LENS", f'{lens}: started on "{req.brief}"')

    for turn in range(1, max_turns + 1):
        must_submit = turn > max_turns - FORCED_TURNS
        _cacheable(messages)
        response = await client.messages.create(
            model=model,
            max_tokens=llm.MAX_TOKENS,
            system=system_blocks,
            tools=tool_defs,
            messages=messages,
            **llm.effort(),
            **({"tool_choice": {"type": "tool", "name": "submit_result"}} if must_submit else {}),
        )
        usage = response.usage
        cached = getattr(usage, "cache_read_input_tokens", 0) or 0
        tokens["in"] += usage.input_tokens + cached + (getattr(usage, "cache_creation_input_tokens", 0) or 0)
        tokens["cached"] += cached
        tokens["out"] += usage.output_tokens
        messages.append({"role": "assistant", "content": response.content})
        said = " ".join(b.text for b in response.content if b.type == "text").strip()
        step = TraceTurn(
            turn=turn, text=said, stop_reason=response.stop_reason or "", output_tokens=usage.output_tokens
        )
        trace.append(step)
        if said:
            log("agent", "THINKING", f"{lens}: {said}")
        log(
            "agent",
            "TURN",
            f"{lens}: turn {turn}{' (submit forced)' if must_submit else ''} · stop {response.stop_reason} · "
            f"{usage.output_tokens:,} tokens out of {llm.MAX_TOKENS:,} · "
            f"{usage.input_tokens + cached + (getattr(usage, 'cache_creation_input_tokens', 0) or 0):,} in",
        )
        if response.stop_reason == "pause_turn":  # a long server-side web search: let it continue
            continue

        uses = [b for b in response.content if b.type == "tool_use"]
        if response.stop_reason == "max_tokens":
            # Cut at MAX_TOKENS. A strict tool call still comes back as valid JSON, only shorter (a submission with
            # one theme where the lens had five), so it is not accepted: every call is answered with an error
            sent = (
                "; ".join(
                    f"submit_result with {submission_shape(u.input)}" if u.name == "submit_result" else u.name
                    for u in uses
                )
                or "no tool call"
            )
            log(
                "agent",
                "CUT",
                f"{lens}: reply cut at {llm.MAX_TOKENS:,} tokens on turn {turn} ({sent}); asked to submit "
                "again, briefly",
                level="warning",
            )
            cut = "Your reply was cut off at the length limit before it was complete. Keep each explanation to one sentence and submit again."
            messages.append(
                {
                    "role": "user",
                    "content": [
                        {"type": "tool_result", "tool_use_id": u.id, "content": cut, "is_error": True} for u in uses
                    ]
                    or [{"type": "text", "text": cut}],
                }
            )
            for u in uses:
                step.calls.append({"name": u.name, "arguments": u.input, "is_error": True, "result": cut})
            continue
        if not uses:
            messages.append(
                {
                    "role": "user",
                    "content": [{"type": "text", "text": "Use the tools, then call submit_result with your result."}],
                }
            )
            continue

        for use in uses:
            if use.name == "submit_result":
                try:
                    result, dropped = to_result(lens, Submission(**use.input), seen, calls)
                except ValidationError:
                    continue  # answered below, with the errors, like every other tool call
                step.calls.append(
                    {
                        "name": "submit_result",
                        "arguments": {},
                        "is_error": False,
                        "result": f"{len(result.themes)} themes, {len(result.links)} links"
                        + (f"; dropped: {', '.join(dropped)}" if dropped else ""),
                    }
                )
                log(
                    "agent",
                    "LENS",
                    f"{lens}: done in {turn} turns · {len(result.themes)} themes · "
                    f"{len(result.links)} links · {len({l.artwork_id for l in result.links})} paintings · "
                    f"{tokens['in']:,} tokens in ({tokens['cached']:,} from cache), {tokens['out']:,} out"
                    + (
                        f"\ndropped (painting never returned by a tool, or unknown theme): {', '.join(dropped)}"
                        if dropped
                        else ""
                    ),
                )
                used = {l.artwork_id for l in result.links}
                return LensRun(result, trace, {a: p for a, p in seen.items() if a in used})

        log("agent", "TOOLS", f"{lens}: turn {turn}: " + " · ".join(_describe(u) for u in uses))
        results = await asyncio.gather(*(_answer(u, tools, seen, lens) for u in uses))
        messages.append({"role": "user", "content": [r for r, _ in results]})
        for use, (answer, found) in zip(uses, results, strict=False):
            if use.name == "submit_result":
                # Kept whole (arguments included): a rejected submission is what explains a failed lens
                step.calls.append(
                    {
                        "name": "submit_result",
                        "arguments": use.input,
                        "is_error": True,
                        "result": answer["content"][:TRACE_RESULT_CHARS],
                    }
                )
                continue
            calls.append(
                ToolCall(turn=turn, name=use.name, arguments=use.input, is_error=answer["is_error"], artwork_ids=found)
            )
            text = " ".join(b["text"] for b in answer["content"] if b["type"] == "text")
            images = sum(b["type"] == "image" for b in answer["content"])
            step.calls.append(
                {
                    "name": use.name,
                    "arguments": use.input,
                    "is_error": answer["is_error"],
                    "result": text[:TRACE_RESULT_CHARS],
                    "images": images,
                }
            )

    raise LensFailed(f"{lens}: no valid result after {max_turns} turns", trace)


CACHE = {"type": "ephemeral"}


def _cacheable(messages: list) -> None:
    """Mark the end of the conversation so far as cacheable (and unmark the previous end): the next request then
    re-reads everything up to here from the cache. With the tools and instructions that is 3 cache breakpoints
    (Anthropic allows 4)."""
    for message in messages:
        if message["role"] == "user" and isinstance(message["content"], list):
            for block in message["content"]:
                if isinstance(block, dict):
                    block.pop("cache_control", None)
    last = messages[-1]
    if last["role"] == "user" and isinstance(last["content"], list) and isinstance(last["content"][-1], dict):
        last["content"][-1]["cache_control"] = CACHE


async def _answer(use, tools, seen: dict, lens: str = "") -> tuple[dict, list[str]]:
    """The tool_result for one tool call (the tool's output, or why it failed), and the paintings it returned."""
    if use.name == "submit_result":
        try:
            Submission(**use.input)
            content, failed = "Submitted.", False
        except ValidationError as err:
            log(
                "agent",
                "REJECTED",
                f"{lens}: submit_result: {validation_summary(err)} · it sent {submission_shape(use.input)}",
                level="warning",
            )
            content, failed = f"Your submission doesn't match the format; fix these and submit again:\n{err}", True
        return {"type": "tool_result", "tool_use_id": use.id, "content": content, "is_error": failed}, []
    try:
        content, failed = await tools.call(use.name, use.input)
    except Exception as err:  # the tool server itself failed: tell Claude, don't crash the lens
        content, failed = [{"type": "text", "text": f"Tool failed: {err}"}], True
    found = []
    for block in content:
        if block["type"] == "text":
            for p in _paintings(block["text"]):
                seen.setdefault(p.artwork_id, p)
                found.append(p.artwork_id)
    return {"type": "tool_result", "tool_use_id": use.id, "content": content, "is_error": failed}, found


def _paintings(text: str) -> list[PaintingSummary]:
    """The paintings in a tool's JSON output (a list of hits, or one painting's record)."""
    try:
        data = json.loads(text)
    except ValueError:
        return []
    items = data if isinstance(data, list) else [data]
    return [
        PaintingSummary(
            artwork_id=d["artwork_id"],
            title=d.get("title") or d["artwork_id"],
            artist=d.get("artist"),
            date=d.get("date") or d.get("date_display"),
        )
        for d in items
        if isinstance(d, dict) and d.get("artwork_id")
    ]


def _describe(use) -> str:
    if use.name == "submit_result":
        return "submit_result (not in the format: sent back with the errors)"
    args = ", ".join(f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in use.input.items())
    return f"{use.name}({args})"
