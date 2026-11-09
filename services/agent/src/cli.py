"""Run one brief from the command line and save the whole result: make exhibit BRIEF="..." [LENSES=visual,artist]

Writes examples/exhibits/<date>-<brief>.json (the ExhibitResponse, with each lens's full trace) and prints each
lens's reasoning, its themes and the chosen paintings. It also writes examples/exhibits/latest.js, which the agent
viewer (services/agent/viewer/index.html) loads on opening, so the viewer always starts on the newest run.
examples/exhibits/ is git-ignored: runs stay on your machine.
"""

import argparse
import asyncio
import json
from datetime import datetime
from pathlib import Path

from polyhistor_schema import ExhibitRequest, SearchFilters
from src.lens import slug
from src.orchestrator import build_exhibit

OUT_DIR = Path("/repo/examples/exhibits")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("brief")
    parser.add_argument("--lenses", default="", help="comma-separated; all of them by default")
    parser.add_argument("--size", type=int, default=10)
    parser.add_argument("--date-from", type=int)
    parser.add_argument("--date-to", type=int)
    args = parser.parse_args()

    req = ExhibitRequest(brief=args.brief, lenses=[l for l in args.lenses.split(",") if l] or None,
                         exhibit_size=args.size, filters=SearchFilters(date_from=args.date_from, date_to=args.date_to),
                         debug=True)
    result = asyncio.run(build_exhibit(req))

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"{datetime.now():%Y%m%d-%H%M}-{slug(args.brief)[:50]}.json"
    out.write_text(json.dumps(result.model_dump(), indent=2, ensure_ascii=False))
    # A script, not JSON: a page opened from disk (file://) may load scripts but not fetch files
    (OUT_DIR / "latest.js").write_text(f"window.LATEST_RUN = {{name: {json.dumps(out.name)}, data: "
                                       f"{json.dumps(result.model_dump(), ensure_ascii=False)}}};\n")

    name = lambda a: (f"{result.paintings[a].title} ({result.paintings[a].artist or 'unknown'})"
                      if a in result.paintings else a)
    for lens, r in result.lenses.items():
        print(f"\n=== {lens} ({len(r.tool_calls)} tool calls)\n{r.reasoning}")
        for t in r.themes:
            n = sum(1 for l in r.links if l.theme_id == t.theme_id)
            print(f"  · {t.name} ({n} paintings): {t.rationale}")
    crosslinked = sum(l.added_by == "orchestrator" for l in result.graph.links)
    print(f"\nGraph: {len(result.graph.themes)} themes · {len(result.graph.artwork_ids)} paintings · "
          f"{len(result.graph.links)} links ({crosslinked} cross-linked) · {len(result.pairs)} pairs")
    print(f"\nExhibit ({len(result.exhibit)} of {len(result.graph.artwork_ids)} candidates, chosen by the "
          f"{result.curated_by}):")
    if result.argument:
        print(result.argument)
    for s in result.sections:
        print(f"\n  [{s.rating}] {s.title} ({s.slots}): {s.idea}")
        for p in (p for p in result.picks if p.section_id == s.section_id):
            print(f"     · {name(p.artwork_id)} ({p.role}): {p.reason}")
    if not result.sections:   # the rule's exhibit: no sections
        for i, artwork_id in enumerate(result.exhibit, start=1):
            print(f"  {i:>2}. {name(artwork_id)}  (score {result.scores.get(artwork_id, 0)})")
    for p in result.pairs:
        print(f"  ↔ {name(p.a)} / {name(p.b)} [{p.type}, {p.proposed_by}]: {p.explanation}")
    if result.failed_lenses:
        print(f"\nFailed lenses: {result.failed_lenses}")
    print(f"\nSaved {out.relative_to('/repo')}. See every step: open services/agent/viewer/index.html "
          "(it shows this run; make exhibit-viewer opens it)")


if __name__ == "__main__":
    main()
