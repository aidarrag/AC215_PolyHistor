"""Fake lenses: canned LensResults so the page, the orchestrator and the tests run with no API key and no tools.

Owner: Alex. The pattern is the one from the course's software-development lecture: a service that doesn't exist yet
(or costs money to call) is replaced by a tiny in-memory fake behind the same interface, and swapped for the real
thing when it lands. Here the interface is run_lens's return value, a LensRun, so the orchestrator's merge and
scoring run unchanged on fake and real lenses alike.

Settings
  AGENT_FAKE=1                     every lens is fake (the page works from a fresh clone, no key, no indexes)
  AGENT_FAKE=visual,historical     only these lenses are fake; the others run for real (a lens owner can work on
                                   their prompt while the rest of the exhibit is placeholder)
  AGENT_FAKE=0 / unset             everything real (the default)

The canned results live in fixtures/lenses_fake.json: one LensResult per lens over the 50-painting AIC fixture,
plus a PaintingSummary for each painting they mention. They were written for the brief "The modern city,
1860-1930"; whatever brief comes in, the fake answers with the same material (its summary says so).
"""

import json
import os
from functools import lru_cache
from pathlib import Path

from polyhistor_schema import ExhibitRequest, LensResult, PaintingSummary, TraceTurn

FIXTURE = Path(__file__).parent.parent / "fixtures" / "lenses_fake.json"


def fake_lenses(available: list[str]) -> set[str]:
    """Which of the available lenses AGENT_FAKE makes fake."""
    setting = os.environ.get("AGENT_FAKE", "0").strip().lower()
    if setting in ("", "0", "false", "no"):
        return set()
    if setting in ("1", "true", "yes", "all"):
        return set(available)
    named = {s.strip() for s in setting.split(",") if s.strip()}
    unknown = named - set(available)
    if unknown:
        raise ValueError(
            f"AGENT_FAKE names unknown lens {', '.join(sorted(unknown))}; available: {', '.join(available)}"
        )
    return named


@lru_cache(maxsize=1)
def _fixture() -> dict:
    return json.loads(FIXTURE.read_text())


def fixture_lenses() -> list[str]:
    return sorted(_fixture()["lenses"])


def fake_run(lens: str, req: ExhibitRequest):
    """A LensRun for `lens` from the fixture, as run_lens would return it. Raises KeyError for a lens the fixture
    doesn't cover (the orchestrator reports it as a failed lens, like any other error)."""
    from src.lens import LensRun  # here, not at the top: lens.py imports the Anthropic settings module

    data = _fixture()
    result = LensResult(**data["lenses"][lens])
    if req.brief.strip() != data["brief"]:
        result = result.model_copy(
            update={
                "summary": f'(Fake lens: canned result for "{data["brief"]}", not for this brief.) ' + result.summary
            }
        )
    used = {link.artwork_id for link in result.links}
    paintings = {a: PaintingSummary(**p) for a, p in data["paintings"].items() if a in used}
    trace = [
        TraceTurn(
            turn=1,
            text=f"(Fake lens {lens}: no model was called; this is fixtures/lenses_fake.json.)",
            calls=[
                {
                    "name": c.name,
                    "arguments": c.arguments,
                    "is_error": c.is_error,
                    "result": f"{len(c.artwork_ids)} paintings",
                }
                for c in result.tool_calls
            ],
        )
    ]
    return LensRun(result=result, trace=trace, paintings=paintings)
